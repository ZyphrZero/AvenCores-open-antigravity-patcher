import os
import re
import sys
import errno
import mmap
import struct
import shutil
import contextlib
import filecmp
from packaging.version import Version
from enum import Enum

from patcher.constants import COLOR_CYAN, MIN_ANTIGRAVITY_VERSION
from patcher.i18n import t
from patcher.utils.console import (
    color,
    info,
    hint,
    ok,
    warn,
    err,
    step,
    print_panel,
)
from patcher.utils.file import (
    file_hash,
    file_size,
    format_bytes,
    fix_posix_permissions,
    resign_macos_bundle,
    resign_macos_binary,
    ensure_macos_writable,
)
from patcher.utils.update import handle_patch_failure
from patcher.utils.admin import terminate_processes
from patcher.utils.atomic import atomic_replace, apply_patches_to_data
from patcher.utils.orchestrator import (
    RENDERER_ROLE_DESC,
    apply_renderer_role_patch,
    renderer_role_state,
)
from patcher.manager.discovery import (
    find_asar_relative_to_manager,
    read_package_json_from_asar,
    get_antigravity_version,
)

BAK_EXT = ".agybak"


class VersionStatus(Enum):
    OK = "ok"
    TOO_OLD = "too_old"
    NOT_FOUND = "not_found"
    PARSE_ERROR = "parse_error"


class Gate:
    def __init__(self, sig, patched, fix, offset=0, desc=""):
        self.sig = re.compile(sig, re.S)
        self.patched = re.compile(patched, re.S)
        self.fix = fix
        self.offset = offset
        self.desc = desc

    def find(self, data):
        m = self.patched.search(data)
        if m:
            if self.patched.search(data, m.end()):
                raise LookupError("patched gate signature is not unique — refusing to guess")
            return ("patched", m.start() + self.offset)
        m = self.sig.search(data)
        if not m:
            raise LookupError("gate signature not found (unsupported version?)")
        if self.sig.search(data, m.end()):
            raise LookupError("gate signature is not unique — refusing to guess")
        return ("unpatched", m.start() + self.offset)

    def resolve(self, data):
        """(kind, write-offset, concrete-gate). The concrete gate carries the fix bytes
        and label to apply — so a MultiGate can hand back the arch-matching sub-gate."""
        kind, off = self.find(data)
        return kind, off, self


class MultiGate:
    """One logical gate whose machine code differs per CPU arch (the Manager's auth check
    compiles to distinct amd64 vs arm64 instructions), so it declares one Gate signature
    per arch. A given binary matches exactly one — different archs share no byte pattern —
    so there's no ambiguity; the first that finds a match wins."""

    def __init__(self, *gates, desc=""):
        self.gates = gates
        self.desc = desc

    def resolve(self, data):
        last_err = None
        for g in self.gates:
            try:
                return g.resolve(data)
            except LookupError as e:
                last_err = e
        raise last_err or LookupError("no gate signature matched")


# language_server.exe / language_server (Go binary) auth validator gate:
# cmp byte[rax+8],0 ; je short  ->  mov byte[rax+8],1 ; nop*2 (x64)
# ldrb w3,[x0,#8] ; tbz w3,#0,skip  ->  mov w3,#1 ; strb w3,[x0,#8] (arm64)
# (hasValidAuth=true)
MANAGER_GATE_X64 = Gate(
    rb"\x80\x78\x08\x00\x74.\x48\x8b.\x24.\x48\x89.\x60",
    rb"\xc6\x40\x08\x01\x90\x90\x48\x8b.\x24.\x48\x89.\x60",
    b"\xc6\x40\x08\x01\x90\x90",
    offset=0,
    desc="hasValidAuth=true (x64)",
)

_ARM64_TBZ_W3_BIT0 = rb"[\x03\x23\x43\x63\x83\xa3\xc3\xe3]..\x36"
_ARM64_TOKEN_SETUP = rb"(?:....){1,2}\x03\x10\x06\xa9"
MANAGER_GATE_ARM64 = Gate(
    rb"\x03\x20\x40\x39" + _ARM64_TBZ_W3_BIT0 + _ARM64_TOKEN_SETUP,
    rb"\x23\x00\x80\x52\x03\x20\x00\x39" + _ARM64_TOKEN_SETUP,
    b"\x23\x00\x80\x52\x03\x20\x00\x39",
    offset=0,
    desc="hasValidAuth=true (arm64)",
)

MANAGER_GATE = MultiGate(MANAGER_GATE_X64, MANAGER_GATE_ARM64, desc="hasValidAuth=true")

# 2.35.1+ added a second, client-side gate: the language server matches the
# protobuf field name "ineligible" in the server response and stops.  Renaming
# it to the same-length "inexigible" in non-executable data makes the client
# ignore that refusal without touching machine instructions.
MANAGER_CLIENT_GATE_OLD = b"ineligible"
MANAGER_CLIENT_GATE_NEW = b"inexigible"
MANAGER_CLIENT_GATE_DESC = "ineligible->inexigible"


def check_antigravity_version(asar_path):
    ver_str = read_package_json_from_asar(asar_path)
    if ver_str is None:
        return VersionStatus.NOT_FOUND, None

    try:
        detected = Version(ver_str)
        minimum = Version(MIN_ANTIGRAVITY_VERSION)
        status = VersionStatus.OK if detected >= minimum else VersionStatus.TOO_OLD
        return status, ver_str
    except Exception:
        return VersionStatus.PARSE_ERROR, ver_str


def check_manager_version(manager_path):
    """Detect and validate Antigravity APP version from sibling app.asar or versioned server directory."""
    asar_path = find_asar_relative_to_manager(manager_path)
    if asar_path:
        return check_antigravity_version(asar_path)

    ver_str = get_antigravity_version(manager_path)
    if ver_str is None:
        return VersionStatus.NOT_FOUND, None
    try:
        detected = Version(ver_str)
        minimum = Version(MIN_ANTIGRAVITY_VERSION)
        status = VersionStatus.OK if detected >= minimum else VersionStatus.TOO_OLD
        return status, ver_str
    except Exception:
        return VersionStatus.PARSE_ERROR, ver_str


@contextlib.contextmanager
def _scan_data(f):
    # Reading a modified signed Mach-O through mmap can cause an uncatchable
    # CODESIGNING SIGKILL on macOS, including during post-write verification.
    if sys.platform == "darwin":
        f.seek(0)
        yield f.read()
        return
    if os.fstat(f.fileno()).st_size == 0:
        yield b""
        return
    mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    try:
        yield mm
    finally:
        mm.close()


@contextlib.contextmanager
def _mapped(path):
    """Read-only bytes-view for signature scanning."""
    with open(path, "rb") as f:
        with _scan_data(f) as data:
            yield data


def is_locked(path):
    """Return True on Windows when the binary is locked by a running process."""
    if os.name != "nt":
        return False

    try:
        with open(path, "r+b"):
            return False
    except OSError:
        return True


def _merge_ranges(ranges):
    if not ranges:
        return []
    ordered = sorted((max(0, s), max(0, e)) for s, e in ranges if e > s)
    if not ordered:
        return []
    merged = [ordered[0]]
    for s, e in ordered[1:]:
        ps, pe = merged[-1]
        if s <= pe:
            merged[-1] = (ps, max(pe, e))
        else:
            merged.append((s, e))
    return merged


def _macho64_protected_ranges(data, slice_off, slice_end):
    """Protected header + instruction-bearing sections within a 64-bit Mach-O slice."""
    out = []
    if slice_off + 32 > slice_end:
        return out
    magic = struct.unpack_from("<I", data, slice_off)[0]
    if magic != 0xFEEDFACF:
        return out
    _, _, _, ncmds, sizeofcmds, _ = struct.unpack_from("<IIIIII", data, slice_off + 4)
    hdr_end = min(slice_end, slice_off + 32 + sizeofcmds)
    out.append((slice_off, hdr_end))

    cmd_off = slice_off + 32
    S_ATTR_SOME_INSTRUCTIONS = 0x00000400
    S_ATTR_PURE_INSTRUCTIONS = 0x80000000
    for _ in range(ncmds):
        if cmd_off + 8 > hdr_end:
            break
        cmd, cmdsize = struct.unpack_from("<II", data, cmd_off)
        if cmdsize < 8 or cmd_off + cmdsize > hdr_end:
            break
        if cmd == 0x19 and cmdsize >= 72:  # LC_SEGMENT_64
            nsects = struct.unpack_from("<I", data, cmd_off + 64)[0]
            sect_off = cmd_off + 72
            for _s in range(nsects):
                if sect_off + 80 > cmd_off + cmdsize:
                    break
                size = struct.unpack_from("<Q", data, sect_off + 40)[0]
                offset, _align, _reloff, _nreloc, flags = struct.unpack_from("<IIIII", data, sect_off + 48)
                if size > 0 and (flags & (S_ATTR_PURE_INSTRUCTIONS | S_ATTR_SOME_INSTRUCTIONS)):
                    s_start = slice_off + offset
                    s_end = min(slice_end, s_start + size)
                    if s_end > s_start:
                        out.append((s_start, s_end))
                sect_off += 80
        cmd_off += cmdsize
    return out


def _get_protected_ranges(data):
    """Return sorted, merged [(start, end)] byte ranges covering executable headers and
    machine-code sections for PE, ELF, and Mach-O binaries.

    String literal renames (Gate 2) are strictly forbidden from touching any byte
    overlapping these ranges, preventing accidental instruction corruption.
    Returns [] for plain non-binary test buffers.
    """
    n = len(data)
    if n < 64:
        return []

    try:
        # 1. Windows PE (MZ ... PE\0\0)
        if data[:2] == b"MZ":
            e_lfanew = struct.unpack_from("<I", data, 0x3C)[0]
            if 0 <= e_lfanew <= n - 24 and data[e_lfanew:e_lfanew + 4] == b"PE\x00\x00":
                num_sec = struct.unpack_from("<H", data, e_lfanew + 6)[0]
                opt_size = struct.unpack_from("<H", data, e_lfanew + 20)[0]
                sec_off = e_lfanew + 24 + opt_size
                if sec_off + num_sec * 40 <= n:
                    ranges = []
                    first_raw = sec_off + num_sec * 40
                    IMAGE_SCN_MEM_EXECUTE = 0x20000000
                    for i in range(num_sec):
                        o = sec_off + i * 40
                        rsize, rptr = struct.unpack_from("<II", data, o + 16)
                        chars = struct.unpack_from("<I", data, o + 36)[0]
                        if rptr > 0:
                            first_raw = min(first_raw, rptr)
                        if rsize > 0 and (chars & IMAGE_SCN_MEM_EXECUTE):
                            ranges.append((rptr, min(n, rptr + rsize)))
                    ranges.append((0, min(n, first_raw)))
                    return _merge_ranges(ranges)

        # 2. Linux ELF (\x7fELF, little-endian 32/64-bit)
        if data[:4] == b"\x7fELF" and data[5] == 1:
            ei_class = data[4]
            PF_X = 0x1
            PT_LOAD = 1
            if ei_class == 2 and n >= 64:
                e_phoff = struct.unpack_from("<Q", data, 0x20)[0]
                e_phentsize, e_phnum = struct.unpack_from("<HH", data, 0x36)
                if e_phentsize >= 56 and e_phoff + e_phentsize * e_phnum <= n:
                    ranges = [(0, min(n, e_phoff + e_phentsize * e_phnum))]
                    for i in range(e_phnum):
                        po = e_phoff + i * e_phentsize
                        p_type, p_flags = struct.unpack_from("<II", data, po)
                        p_offset, _vaddr, _paddr, p_filesz = struct.unpack_from("<QQQQ", data, po + 8)
                        if p_type == PT_LOAD and (p_flags & PF_X) and p_filesz > 0:
                            ranges.append((p_offset, min(n, p_offset + p_filesz)))
                    return _merge_ranges(ranges)
            elif ei_class == 1 and n >= 52:
                e_phoff = struct.unpack_from("<I", data, 0x1C)[0]
                e_phentsize, e_phnum = struct.unpack_from("<HH", data, 0x2A)
                if e_phentsize >= 32 and e_phoff + e_phentsize * e_phnum <= n:
                    ranges = [(0, min(n, e_phoff + e_phentsize * e_phnum))]
                    for i in range(e_phnum):
                        po = e_phoff + i * e_phentsize
                        p_type, p_offset, _vaddr, _paddr, p_filesz, _memsz, p_flags = struct.unpack_from("<IIIIIII", data, po)
                        if p_type == PT_LOAD and (p_flags & PF_X) and p_filesz > 0:
                            ranges.append((p_offset, min(n, p_offset + p_filesz)))
                    return _merge_ranges(ranges)

        # 3. macOS Mach-O 64-bit or Universal/Fat binary
        magic_le = struct.unpack_from("<I", data, 0)[0]
        magic_be = struct.unpack_from(">I", data, 0)[0]
        if magic_le == 0xFEEDFACF:
            return _merge_ranges(_macho64_protected_ranges(data, 0, n))
        if magic_be == 0xCAFEBABE and n >= 8:
            nfat = struct.unpack_from(">I", data, 4)[0]
            if 0 < nfat <= 16 and 8 + nfat * 20 <= n:
                ranges = [(0, 8 + nfat * 20)]
                for i in range(nfat):
                    fo = 8 + i * 20
                    _cpu, _sub, offset, size, _align = struct.unpack_from(">IIIII", data, fo)
                    if offset + size <= n:
                        ranges.extend(_macho64_protected_ranges(data, offset, offset + size))
                return _merge_ranges(ranges)
    except Exception:
        return []

    return []


def _overlaps_protected(pos, length, protected_ranges):
    if not protected_ranges:
        return False
    end = pos + length
    lo, hi = 0, len(protected_ranges) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        rs, re_ = protected_ranges[mid]
        if end <= rs:
            hi = mid - 1
        elif pos >= re_:
            lo = mid + 1
        else:
            return True
    return False


def _count_sub(data, needle, protected_ranges=None):
    """Count non-overlapping occurrences in bytes-like/mmap data outside protected code ranges."""
    count = 0
    start = 0
    nlen = len(needle)
    while True:
        idx = data.find(needle, start)
        if idx < 0:
            return count
        if not _overlaps_protected(idx, nlen, protected_ranges):
            count += 1
        start = idx + nlen


def _client_gate_state(data, protected_ranges=None):
    if protected_ranges is None:
        protected_ranges = _get_protected_ranges(data)
    old = _count_sub(data, MANAGER_CLIENT_GATE_OLD, protected_ranges)
    new = _count_sub(data, MANAGER_CLIENT_GATE_NEW, protected_ranges)
    if old == 0 and new == 0:
        return "not_applicable"
    if old == 0:
        return "patched"
    if new == 0:
        return "unpatched"
    return "partial"


def _apply_client_gate(data):
    """Apply the equal-length ineligible -> inexigible rename outside executable code sections.

    Returns (new_data, replaced_count). Versions without the literal are left untouched.
    """
    protected = _get_protected_ranges(data)
    nlen = len(MANAGER_CLIENT_GATE_OLD)

    if not protected:
        count = _count_sub(data, MANAGER_CLIENT_GATE_OLD)
        if count:
            data = data.replace(MANAGER_CLIENT_GATE_OLD, MANAGER_CLIENT_GATE_NEW)
        return data, count

    buf = data if isinstance(data, bytearray) else bytearray(data)
    count = 0
    start = 0
    while True:
        idx = buf.find(MANAGER_CLIENT_GATE_OLD, start)
        if idx < 0:
            break
        if not _overlaps_protected(idx, nlen, protected):
            buf[idx:idx + nlen] = MANAGER_CLIENT_GATE_NEW
            count += 1
        start = idx + nlen

    if isinstance(data, bytes):
        return (bytes(buf) if count else data), count
    return buf, count


def _verify_protected_ranges_intact(
    before_bytes,
    after_bytes,
    protected_ranges,
    allowed_write=None,
    allowed_writes=None,
):
    """Verify no protected header/code byte changed outside explicitly allowed write spans."""
    if len(before_bytes) != len(after_bytes):
        raise RuntimeError(f"binary size changed ({len(before_bytes)} -> {len(after_bytes)})")
    spans = list(allowed_writes or ())
    if allowed_write is not None:
        spans.append(allowed_write)
    spans = _merge_ranges(spans)

    for rs, re_ in protected_ranges:
        cursor = rs
        for aw_s, aw_e in spans:
            if aw_e <= cursor:
                continue
            if aw_s >= re_:
                break
            if cursor < aw_s and before_bytes[cursor:aw_s] != after_bytes[cursor:aw_s]:
                raise RuntimeError(
                    f"unexpected modification in protected binary range 0x{cursor:x}..0x{aw_s:x}"
                )
            cursor = max(cursor, aw_e)
            if cursor >= re_:
                break
        if cursor < re_ and before_bytes[cursor:re_] != after_bytes[cursor:re_]:
            raise RuntimeError(
                f"unexpected modification in protected binary range 0x{cursor:x}..0x{re_:x}"
            )


def _combine_manager_status(auth_state, client_state):
    if auth_state == "patched" and client_state in ("patched", "not_applicable"):
        return "patched"
    if auth_state == "unpatched" and client_state in ("unpatched", "not_applicable"):
        return "unpatched"
    return "partial"


def get_manager_orchestrator_status(path):
    """Return independent Orchestrator role-filter status for Antigravity APP:
    'unpatched' | 'patched' | 'partial' | 'not_applicable' | 'unknown'."""
    if not path or not os.path.isfile(path):
        return "unknown"
    try:
        with _mapped(path) as d:
            return renderer_role_state(d)
    except (OSError, ValueError):
        return "unknown"


def get_detailed_status(path):
    """Return structured status metadata for CLI display and patch orchestration.

    `status` reflects only eligibility gates (auth + client gate); `orch_state` is
    tracked independently so Orchestrator unlock never mixes with eligibility PATCH.
    """
    res = {
        "status": "unknown",
        "gate": None,
        "auth_state": "unknown",
        "client_state": "unknown",
        "orch_state": "unknown",
        "backup_stale": False,
    }
    if not path or not os.path.isfile(path):
        return res
    try:
        with _mapped(path) as d:
            try:
                orch_state = renderer_role_state(d)
            except ValueError:
                orch_state = "unknown"
            res["orch_state"] = orch_state
            try:
                auth_state, _off, g = MANAGER_GATE.resolve(d)
            except LookupError:
                return res
            protected = _get_protected_ranges(d)
            client_state = _client_gate_state(d, protected)
            final_state = _combine_manager_status(auth_state, client_state)
            res.update({
                "status": final_state,
                "gate": g,
                "auth_state": auth_state,
                "client_state": client_state,
            })
    except OSError:
        return res

    bak = path + BAK_EXT
    if (
        res["status"] == "unpatched"
        and res["orch_state"] in ("unpatched", "not_applicable")
        and os.path.isfile(bak)
    ):
        try:
            if file_size(bak) != file_size(path) or not filecmp.cmp(path, bak, shallow=False):
                res["backup_stale"] = True
        except OSError:
            pass
    return res


def get_status(path):
    detail = get_detailed_status(path)
    return (detail["status"], detail["gate"])


def is_already_patched(path):
    return get_status(path)[0] == "patched"


def _make_backup(path, refresh_allowed=False):
    bak = path + BAK_EXT
    if os.path.exists(bak):
        if filecmp.cmp(path, bak, shallow=False):
            return
        if not refresh_allowed:
            warn(t(
                f"Backup already exists and differs from current binary; preserving {os.path.basename(bak)}",
                f"备份文件已存在且与当前二进制不同，保留纯净备份 {os.path.basename(bak)}",
            ))
            return
        info(t(
            f"Backup is stale (app updated) — refreshing {os.path.basename(path)}{BAK_EXT}",
            f"检测到应用已更新，正在刷新备份 -> {os.path.basename(path)}{BAK_EXT}",
        ))
    else:
        info(t(f"Creating backup -> {os.path.basename(path)}{BAK_EXT}", f"正在创建备份 -> {os.path.basename(path)}{BAK_EXT}"))
    if sys.platform == "darwin":
        ensure_macos_writable(path)
    try:
        shutil.copy2(path, bak)
    except (PermissionError, OSError) as e:
        need_retry = (
            sys.platform == "darwin"
            and isinstance(e, OSError)
            and e.errno in (errno.EPERM, errno.EACCES)
        )
        if need_retry:
            warn(t("Backup blocked by macOS flags, retrying after removing flags...", "macOS 标志阻止创建备份，清除标志后重试..."))
            ensure_macos_writable(path)
            shutil.copy2(path, bak)
        else:
            raise
    fix_posix_permissions(bak)
    ok(t(f"Backup: {os.path.basename(bak)} ({format_bytes(file_size(bak))})", f"已创建备份: {os.path.basename(bak)} ({format_bytes(file_size(bak))})"))


def do_patch_manager(path):
    from patcher.cli import confirmed
    from patcher.utils.captcha import confirm_with_captcha

    if not path or not os.path.isfile(path):
        from patcher.cli import offer_download_and_block
        offer_download_and_block("Antigravity APP")
        return

    hash_before = file_hash(path)
    info(t(f"Target: {color(path, COLOR_CYAN)}", f"目标路径: {color(path, COLOR_CYAN)}"))
    hint(t(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}", f"文件大小: {color(format_bytes(file_size(path)), COLOR_CYAN)}"))

    ver_status, ver_str = check_manager_version(path)
    if ver_status == VersionStatus.TOO_OLD:
        err(t(f"Unsupported version: {ver_str}", f"不支持的版本: {ver_str}"))
        err(t(f"Minimum required: {MIN_ANTIGRAVITY_VERSION}", f"最低支持版本: {MIN_ANTIGRAVITY_VERSION}"))
        hint(t("Please update Antigravity APP and try again.", "请升级 Antigravity APP 后重试。"))
        if not confirmed(t("Proceed anyway?", "是否仍然强制继续？")):
            return
    elif ver_status == VersionStatus.NOT_FOUND:
        warn(t("Could not detect Antigravity APP version (app.asar or versioned path not found).", "无法检测 Antigravity APP 版本号（未找到 app.asar 或版本目录）。"))
        if not confirmed(t("Proceed without version check?", "是否跳过版本检查继续执行？")):
            return
    elif ver_status == VersionStatus.PARSE_ERROR:
        warn(t(f"Could not parse version string: {ver_str}", f"无法解析版本号字符串: {ver_str}"))
        if not confirmed(t("Proceed anyway?", "是否仍然继续？")):
            return
    print()

    write_success = False
    off = 0
    auth_gate_applied_now = False
    client_gate_replaced = 0
    client_state = "unknown"

    for attempt in range(2):
        if is_locked(path):
            if attempt == 0:
                warn(t("Binary is locked (Antigravity APP is running).", "二进制文件被占用（Antigravity APP 正在运行）。"))
                if confirmed(t("Would you like to automatically close running Antigravity APP processes and retry?", "是否自动关闭正在运行的 Antigravity APP 相关进程并重试？")):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide", "language_server"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t("File is locked — close the app first.", "文件仍被占用 — 请先完全关闭客户端。"))
            return

        matched_gate = None
        force_repatch = False
        orch_state = "not_applicable"
        try:
            with _mapped(path) as d:
                try:
                    kind, off, matched_gate = MANAGER_GATE.resolve(d)
                except LookupError as e:
                    err(f"{e}")
                    handle_patch_failure()
                    return
                try:
                    orch_state = renderer_role_state(d)
                except ValueError:
                    orch_state = "unknown"
                protected = _get_protected_ranges(d)
                client_state = _client_gate_state(d, protected)
                combined = _combine_manager_status(kind, client_state)
                if combined == "patched":
                    hint(t("Antigravity APP already patched (auth + client gate).", "Antigravity APP 已打补丁（认证 + 客户端双门控）。"))
                    if not confirm_with_captcha(t("Apply patch anyway?", "是否仍然重新应用补丁？")):
                        return
                    force_repatch = True
                elif combined == "partial":
                    hint(t("Partially patched — applying the missing gate.", "检测到半补丁状态 — 正在补齐缺失的门控。"))
        except OSError as e:
            err(t(f"Read error: {e}", f"读取文件失败: {e}"))
            return

        # Only refresh .agybak when the binary has neither eligibility nor Orchestrator edits.
        refresh_backup = (combined == "unpatched" and orch_state in ("unpatched", "not_applicable"))
        try:
            _make_backup(path, refresh_allowed=refresh_backup)
        except (PermissionError, OSError) as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            if sys.platform == "darwin":
                hint(t("macOS blocked writing inside Antigravity.app (Errno 1 Operation not permitted).", "macOS 阻止了在 Antigravity.app 内写入文件 (Errno 1 Operation not permitted)。"))
                hint(t("Close Antigravity APP, then re-run the patcher with sudo:", "请先关闭 Antigravity APP，再使用 sudo 重新运行补丁工具："))
                hint("  sudo python main.py   (or sudo ./Open_AG_Patcher)")
                hint(t("If it still fails: ls -lO shows 'uchg' flag -> patcher already tried 'chflags nouchg'.", "若仍失败：可在系统设置中为终端授予「完全磁盘访问权限」。"))
            else:
                hint(t("No write access — re-run as admin/root and close Antigravity APP first.", "无写入权限 — 请先关闭 Antigravity APP 并以管理员/root 身份重新运行。"))
            handle_patch_failure()
            return

        try:
            source_path = path
            bak = path + BAK_EXT
            if (
                force_repatch
                and orch_state in ("unpatched", "not_applicable")
                and os.path.isfile(bak)
                and file_size(bak) == file_size(path)
            ):
                if get_status(bak)[0] == "unpatched":
                    source_path = bak

            with open(source_path, "rb") as f:
                orig_bytes = f.read()

            bdata = bytearray(orig_bytes)
            src_kind, src_off, src_gate = MANAGER_GATE.resolve(bdata)
            off = src_off
            matched_gate = src_gate
            protected = _get_protected_ranges(bdata)

            allowed_writes = []
            if src_kind == "unpatched" or force_repatch:
                bdata = apply_patches_to_data(bdata, [(src_off, src_gate)])
                auth_gate_applied_now = True
                allowed_writes.append((src_off, src_off + len(src_gate.fix)))
            else:
                auth_gate_applied_now = False

            bdata, client_gate_replaced = _apply_client_gate(bdata)
            if _count_sub(bdata, MANAGER_CLIENT_GATE_OLD, protected):
                raise RuntimeError("client gate literal remains in data section after patch")

            _verify_protected_ranges_intact(
                orig_bytes, bdata, protected, allowed_writes=allowed_writes
            )

            if sys.platform == "darwin":
                ensure_macos_writable(path)
            atomic_replace(path, bytes(bdata))

            write_success = True
            break
        except PermissionError as e:
            if attempt == 0:
                if sys.platform == "darwin":
                    warn(t(f"Write blocked by macOS (flags/owner): {e}", f"macOS 阻止写入（锁定标志/属主）: {e}"))
                    ensure_macos_writable(path)
                    import time
                    time.sleep(0.5)
                    continue
                warn(t(f"Permission denied (file locked): {e}", f"权限被拒绝（文件被占用）: {e}"))
                if confirmed(t("Would you like to automatically close running processes and retry?", "是否自动关闭正在运行的相关进程并重试？")):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide", "language_server"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t(f"Write error (Permission denied): {e}", f"写入失败（权限不足）: {e}"))
            if sys.platform == "darwin":
                hint(t("Close Antigravity APP and re-run with sudo: sudo python main.py", "请先关闭 Antigravity APP 并使用 sudo 重试: sudo python main.py"))
            handle_patch_failure()
            return
        except OSError as e:
            if e.errno in (errno.EPERM, errno.EACCES) and attempt == 0 and sys.platform == "darwin":
                warn(t(f"Write blocked by macOS (flags/owner): {e}", f"macOS 阻止写入（锁定标志/属主）: {e}"))
                ensure_macos_writable(path)
                import time
                time.sleep(0.5)
                continue
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            handle_patch_failure()
            return
        except Exception as e:
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            handle_patch_failure()
            return

    if not write_success:
        handle_patch_failure()
        return

    hash_after = file_hash(path)
    resign_macos_bundle(path)
    resign_macos_binary(path)
    print()
    already_suffix = t("already patched", "已打补丁")
    gate1_note = matched_gate.desc if auth_gate_applied_now else f"{matched_gate.desc} ({already_suffix})"
    step(t("Patch manager auth gate", "修补服务端认证门控"), True, gate1_note)
    if client_gate_replaced:
        step(
            t("Patch manager client gate", "修补客户端资格门控"),
            True,
            t(f"{MANAGER_CLIENT_GATE_DESC} ({client_gate_replaced} occurrences)", f"{MANAGER_CLIENT_GATE_DESC}（共替换 {client_gate_replaced} 处）"),
        )
    elif client_state == "patched":
        step(t("Patch manager client gate", "修补客户端资格门控"), True, f"{MANAGER_CLIENT_GATE_DESC} ({already_suffix})")
    print()
    kept_suffix = "" if auth_gate_applied_now else t(" (kept)", " (保持)")
    panel_rows = [
        (t("Target", "目标文件"), os.path.basename(path)),
        (t("Auth gate", "认证门控"), f"{matched_gate.desc} @ 0x{off:x}" + kept_suffix),
    ]
    if client_gate_replaced:
        panel_rows.append(
            (t("Client gate", "客户端门控"), f"{MANAGER_CLIENT_GATE_DESC} ({client_gate_replaced})")
        )
    elif client_state == "patched":
        panel_rows.append((t("Client gate", "客户端门控"), f"{MANAGER_CLIENT_GATE_DESC} ({already_suffix})"))
    if hash_before and hash_after:
        panel_rows.append((t("Before", "修补前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "修补后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("PATCH COMPLETE", "补丁修补完成"), panel_rows)
    hint(t("Restart Antigravity APP for the changes to take effect.", "请重启 Antigravity APP 使修改生效。"))


def do_patch_manager_orchestrator(path):
    """Independently unlock Orchestrator role selection in Antigravity APP (embedded main.js)."""
    from patcher.cli import confirmed
    from patcher.utils.captcha import confirm_with_captcha

    if not path or not os.path.isfile(path):
        err(t("Antigravity APP (language_server) path is not set or not found.", "未设置或未找到 Antigravity APP (language_server) 路径。"))
        return False

    hash_before = file_hash(path)
    info(t(f"Target: {color(path, COLOR_CYAN)}", f"目标路径: {color(path, COLOR_CYAN)}"))
    hint(t(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}", f"文件大小: {color(format_bytes(file_size(path)), COLOR_CYAN)}"))
    print()

    write_success = False
    for attempt in range(2):
        if is_locked(path):
            if attempt == 0:
                warn(t("Binary is locked (Antigravity APP is running).", "二进制文件被占用（Antigravity APP 正在运行）。"))
                if confirmed(t("Would you like to automatically close running Antigravity APP processes and retry?", "是否自动关闭正在运行的 Antigravity APP 相关进程并重试？")):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide", "language_server"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t("File is locked — close the app first.", "文件仍被占用 — 请先完全关闭客户端。"))
            return False

        try:
            with _mapped(path) as d:
                try:
                    orch_state = renderer_role_state(d)
                except ValueError as e:
                    err(f"Orchestrator role filter: {e}")
                    handle_patch_failure()
                    return False

                if orch_state == "not_applicable":
                    hint(t(
                        "This Antigravity APP build does not contain an Orchestrator role filter (nothing to unlock).",
                        "当前 Antigravity APP 构建不含 Orchestrator 角色过滤器（无需解限）。",
                    ))
                    return True
                if orch_state == "patched":
                    hint(t("Antigravity APP Orchestrator roles are already unlocked.", "Antigravity APP 的 Orchestrator 角色限制已解除。"))
                    if not confirm_with_captcha(t("Re-apply Orchestrator unlock anyway?", "是否仍然重新应用 Orchestrator 解限？")):
                        return True

                try:
                    auth_state, _off, _g = MANAGER_GATE.resolve(d)
                    protected = _get_protected_ranges(d)
                    client_state = _client_gate_state(d, protected)
                    elig_status = _combine_manager_status(auth_state, client_state)
                except LookupError:
                    elig_status = "unpatched"
        except OSError as e:
            err(t(f"Read error: {e}", f"读取文件失败: {e}"))
            return False

        refresh_backup = (elig_status == "unpatched" and orch_state == "unpatched")
        try:
            _make_backup(path, refresh_allowed=refresh_backup)
        except (PermissionError, OSError) as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            handle_patch_failure()
            return False

        try:
            with open(path, "rb") as f:
                orig_bytes = f.read()
            bdata = bytearray(orig_bytes)
            protected = _get_protected_ranges(bdata)
            bdata, status, orch_spans = apply_renderer_role_patch(bdata)
            if status == "patched":
                ok(t("Orchestrator roles already unlocked (no bytes changed).", "Orchestrator 角色限制已处于解限状态（文件无需变更）。"))
                return True
            if status != "applied":
                err(t("Could not apply Orchestrator role unlock.", "无法应用 Orchestrator 角色解限。"))
                return False

            _verify_protected_ranges_intact(
                orig_bytes, bdata, protected, allowed_writes=orch_spans
            )
            if sys.platform == "darwin":
                ensure_macos_writable(path)
            atomic_replace(path, bytes(bdata))
            write_success = True
            break
        except PermissionError as e:
            if attempt == 0:
                if sys.platform == "darwin":
                    warn(t(f"Write blocked by macOS (flags/owner): {e}", f"macOS 阻止写入（锁定标志/属主）: {e}"))
                    ensure_macos_writable(path)
                    import time
                    time.sleep(0.5)
                    continue
                warn(t(f"Permission denied (file locked): {e}", f"权限被拒绝（文件被占用）: {e}"))
                if confirmed(t("Would you like to automatically close running processes and retry?", "是否自动关闭正在运行的相关进程并重试？")):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide", "language_server"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t(f"Write error (Permission denied): {e}", f"写入失败（权限不足）: {e}"))
            handle_patch_failure()
            return False
        except OSError as e:
            if e.errno in (errno.EPERM, errno.EACCES) and attempt == 0 and sys.platform == "darwin":
                warn(t(f"Write blocked by macOS (flags/owner): {e}", f"macOS 阻止写入（锁定标志/属主）: {e}"))
                ensure_macos_writable(path)
                import time
                time.sleep(0.5)
                continue
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            handle_patch_failure()
            return False
        except Exception as e:
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            handle_patch_failure()
            return False

    if not write_success:
        handle_patch_failure()
        return False

    hash_after = file_hash(path)
    resign_macos_bundle(path)
    resign_macos_binary(path)
    print()
    step(t("Unlock Orchestrator role filter", "解除 Orchestrator 角色过滤限制"), True, RENDERER_ROLE_DESC)
    print()
    panel_rows = [
        (t("Target", "目标文件"), os.path.basename(path)),
        (t("Orchestrator", "编排器解限"), RENDERER_ROLE_DESC),
    ]
    if hash_before and hash_after:
        panel_rows.append((t("Before", "修补前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "修补后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("ORCHESTRATOR UNLOCK COMPLETE", "Orchestrator 解限完成"), panel_rows)
    hint(t("Restart Antigravity APP for the changes to take effect.", "请重启 Antigravity APP 使修改生效。"))
    return True


def do_restore_manager(path):
    from patcher.cli import confirmed

    if not os.path.isfile(path):
        err(t(f"Target is not a file: {path}", f"目标不是有效文件: {path}"))
        return

    bak = path + BAK_EXT
    if not os.path.exists(bak):
        warn(t(f"No backup for {os.path.basename(path)} (nothing to restore).", f"未找到 {os.path.basename(path)} 的备份文件（无需还原）。"))
        return

    cur_size = file_size(path)
    bak_size = file_size(bak)
    if bak_size <= 0:
        err(t(f"Backup file is empty or unreadable: {bak}", f"备份文件为空或无法读取: {bak}"))
        return

    if bak_size != cur_size:
        warn(t(
            f"Backup size ({format_bytes(bak_size)}) differs from current binary ({format_bytes(cur_size)}) — backup may belong to an older Antigravity APP version!",
            f"备份大小 ({format_bytes(bak_size)}) 与当前二进制 ({format_bytes(cur_size)}) 不一致 — 备份可能属于旧版 Antigravity APP！",
        ))
        warn(t("Restoring a mismatched binary can prevent Antigravity APP from starting.", "还原版本不匹配的二进制可能导致 Antigravity APP 无法启动。"))
        if not confirmed(t("Restore mismatched backup anyway?", "是否仍然强制还原此不匹配的备份？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return

    bak_detail = get_detailed_status(bak)
    bak_status = bak_detail["status"]
    bak_orch = bak_detail["orch_state"]
    if bak_status in ("patched", "partial") or bak_orch in ("patched", "partial"):
        warn(t(
            f"Backup file itself appears modified (auth={bak_status}, orchestrator={bak_orch})!",
            f"备份文件本身包含修改（资格={bak_status}，编排器={bak_orch}），并非纯净原件！",
        ))
        if not confirmed(t("Restore this modified backup anyway?", "是否仍然还原这份已修改的备份？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return
    elif bak_status == "unknown":
        warn(t("Backup file does not match known Antigravity APP signatures.", "备份文件未匹配到已知的 Antigravity APP 特征签名。"))
        if not confirmed(t("Restore unverified backup anyway?", "是否仍然还原此未经验证的备份？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return

    cur_detail = get_detailed_status(path)
    status = cur_detail["status"]
    orch_status = cur_detail["orch_state"]
    if status not in ("patched", "partial") and orch_status not in ("patched", "partial"):
        warn(t("Antigravity APP is currently not patched — skipping restore.", "Antigravity APP 当前未打补丁或解限 — 默认跳过还原。"))
        if not confirmed(t("Restore from backup anyway?", "是否仍然从备份覆盖还原？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return

    if is_locked(path):
        err(t("Binary is locked — close the app first.", "二进制文件被占用 — 请先关闭客户端。"))
        return

    if not confirmed(t("Restore Antigravity APP from backup?", "确认从备份还原 Antigravity APP？")):
        hint(t("Restore cancelled.", "已取消还原操作。"))
        return

    hash_before = file_hash(path)
    try:
        with open(bak, "rb") as f:
            bak_data = f.read()
        if sys.platform == "darwin":
            ensure_macos_writable(path)
        atomic_replace(path, bak_data, meta_source=bak, preserve_times=True)
        fix_posix_permissions(path)
    except Exception as e:
        err(t(f"Restore error: {e}", f"还原出错: {e}"))
        return

    hash_after = file_hash(path)
    resign_macos_bundle(path)
    resign_macos_binary(path)
    print()
    panel_rows = [(t("Target", "目标文件"), os.path.basename(path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append((t("Before", "还原前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "还原后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("RESTORE COMPLETE", "备份还原完成"), panel_rows)
