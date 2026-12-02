import os
import re
import sys
import errno
import mmap
import shutil
import struct
import contextlib
import filecmp

from patcher.constants import COLOR_CYAN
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

BAK_EXT = ".agybak"


# ----------------------------------------------------------------------- Gate --
# Machine-code byte-signature patching for Go binaries (agy / agy.exe).
# Signatures compile with re.S so '.' also matches displacement byte 0x0a.
def _find_anchored(data, regex, anchor, offset):
    """Fast C-level substring pre-filter + O(1) anchored regex verification.
    Mathematically equivalent to [m.start() + offset for m in regex.finditer(data)]
    whenever `anchor` sits at fixed `offset` from match start, avoiding slow
    byte-by-byte regex backtracking on 250+ MB binaries when patterns start with wildcards.
    """
    offsets = []
    start = 0
    while True:
        idx = data.find(anchor, start)
        if idx < 0:
            break
        cand = idx - offset
        if cand >= 0:
            m = regex.match(data, cand)
            if m is not None:
                offsets.append(idx)
                start = m.end() + offset
                continue
        start = idx + 1
    return offsets


def _detect_binary_arch(data):
    """Return 'x64', 'arm64', or None from PE / ELF / Mach-O 64 headers."""
    if len(data) < 64:
        return None
    try:
        if data[:2] == b"MZ":
            pe_off = struct.unpack_from("<I", data, 0x3C)[0]
            if 0 <= pe_off <= len(data) - 6 and data[pe_off:pe_off + 4] == b"PE\x00\x00":
                mach = struct.unpack_from("<H", data, pe_off + 4)[0]
                return "x64" if mach == 0x8664 else "arm64" if mach == 0xAA64 else None
        if data[:4] == b"\x7fELF":
            mach = struct.unpack_from("<H", data, 0x12)[0]
            return "x64" if mach == 62 else "arm64" if mach == 183 else None
        magic = struct.unpack_from("<I", data, 0)[0]
        if magic == 0xFEEDFACF:
            cputype = struct.unpack_from("<I", data, 4)[0]
            return "x64" if cputype == 0x01000007 else "arm64" if cputype == 0x0100000C else None
    except Exception:
        return None
    return None


def _has_pe_authenticode(data):
    """Return True if data is a Windows PE image carrying a non-empty Authenticode SecurityDir."""
    if len(data) < 0x100 or data[:2] != b"MZ":
        return False
    try:
        pe_off = struct.unpack_from("<I", data, 0x3C)[0]
        if pe_off < 0 or pe_off + 24 > len(data) or data[pe_off:pe_off + 4] != b"PE\x00\x00":
            return False
        opt_off = pe_off + 24
        magic = struct.unpack_from("<H", data, opt_off)[0]
        if magic not in (0x10B, 0x20B):
            return False
        # DataDirectory[4] = IMAGE_DIRECTORY_ENTRY_SECURITY
        sec_dd_off = opt_off + (112 if magic == 0x20B else 96) + 4 * 8
        if sec_dd_off + 8 > len(data):
            return False
        sec_rva, sec_size = struct.unpack_from("<II", data, sec_dd_off)
        return sec_rva > 0 and sec_size > 0
    except Exception:
        return False


class Gate:
    def __init__(self, sig, patched, fix, offset=0, desc="", sig_anchor=None, arch=None):
        self.sig = re.compile(sig, re.S)
        self.patched = re.compile(patched, re.S)
        self.fix = fix
        self.offset = offset
        self.desc = desc
        self.sig_anchor = sig_anchor
        self.arch = arch

    def find(self, data):
        """Return ('patched' | 'unpatched', [file offsets to write at]).
        Raises LookupError if neither signature is present (unsupported build).
        Multiple occurrences are allowed and all are patched."""
        if self.sig_anchor is not None:
            patched_offsets = _find_anchored(data, self.patched, self.fix, self.offset)
            if patched_offsets:
                return ("patched", patched_offsets)
            unpatched_offsets = _find_anchored(data, self.sig, self.sig_anchor, self.offset)
        else:
            patched_offsets = [m.start() + self.offset for m in self.patched.finditer(data)]
            if patched_offsets:
                return ("patched", patched_offsets)
            unpatched_offsets = [m.start() + self.offset for m in self.sig.finditer(data)]
        if not unpatched_offsets:
            raise LookupError("gate signature not found (unsupported version?)")
        return ("unpatched", unpatched_offsets)


    def resolve(self, data):
        """(kind, [write-offsets], concrete-gate). The concrete gate carries the fix bytes
        and label to apply — so a MultiGate can hand back the arch-matching sub-gate."""
        kind, offsets = self.find(data)
        return kind, offsets, self

    def resolve_all(self, data):
        """Return [(kind, [write-offsets], concrete-gate)] as a single-element list."""
        return [self.resolve(data)]


class MultiGate:
    """One logical gate whose machine code differs per CPU arch and per build
    (the CLI eligibility check compiles to distinct instructions on amd64 vs
    arm64, and Apple reshaped it again in 1.2.7), so it declares one Gate
    signature per variant. Architectures never overlap, but one binary CAN
    match several same-arch gates at once (arm64 1.2.7 has both the inline w2
    check in the screen function and the w4 check inside the check helper) —
    every unpatched match must be patched, otherwise the screen survives."""

    def __init__(self, *gates, desc=""):
        self.gates = gates
        self.desc = desc

    def resolve_all(self, data):
        """Return all matching sub-gates as [(kind, [write-offsets], concrete-gate)].
        Raises LookupError if no sub-gate signature matched."""
        detected_arch = _detect_binary_arch(data)
        matches = []
        err = None
        for g in self.gates:
            if detected_arch and getattr(g, "arch", None) and g.arch != detected_arch:
                continue
            try:
                matches.append(g.resolve(data))
            except LookupError as e:
                err = e
        if not matches:
            raise err or LookupError("no gate signature matched")
        return matches


# ---------------------------------------------------------------------------
# Gate 1: CLI eligibility checks (cli/backend).
# x64 (IneligibilityFromResult):
#   test rax,rax ; je eligible ; cmp byte[rax+8],0 ; jne eligible
# Repeating the non-null test keeps ZF=0 so jne always takes the eligible branch.
# Pattern is restricted to the 16-byte check core since trailing call/spills vary.
CLI_GATE_X64 = Gate(
    rb"\x48\x85\xc0\x0f\x84....\x80\x78\x08\x00\x0f\x85....",
    rb"\x48\x85\xc0\x0f\x84....\x48\x85\xc0\x90\x0f\x85....",
    b"\x48\x85\xc0\x90",
    offset=9,
    desc="eligibility screen off (x64, rax)",
    sig_anchor=b"\x80\x78\x08\x00",
    arch="x64",
)
# x64 (CLI 1.5.x+, inline check in handleAuthResult.func1 — x64 counterpart of arm64 w2):
#   test rcx,rcx ; je eligible ; cmp byte[rcx+8],0 ; jne eligible ; mov rax,rcx
# After transient-error retry refactoring in 1.5.21+, Go keeps *AuthResult in rcx
# in the outer caller closure; repeating test rcx,rcx keeps ZF=0 so jne selects eligible.
CLI_GATE_X64_RCX = Gate(
    rb"\x48\x85\xc9\x0f\x84....\x80\x79\x08\x00\x0f\x85....\x48\x89\xc8",
    rb"\x48\x85\xc9\x0f\x84....\x48\x85\xc9\x90\x0f\x85....\x48\x89\xc8",
    b"\x48\x85\xc9\x90",
    offset=9,
    desc="eligibility screen off (x64, rcx)",
    sig_anchor=b"\x80\x79\x08\x00",
    arch="x64",
)
# x64 (CLI 1.5.x+): (*AuthStatus).EligibilityError entry -> return nil (RAX=0, RBX=0):
#   xor eax,eax ; xor ebx,ebx ; ret
# Covers all local wait/UI paths (waitForEligibility, userInputLoop, initAuth.func1,
# printmode.waitForEligibility, classifyModels). Matches uniquely across Linux
# (glibc/musl), macOS, and Windows x64 builds.
CLI_GATE_ELIG_ERR_X64 = Gate(
    rb"\x49\x3b\x66\x10\x0f\x86....\x55\x48\x89\xe5\x48\x83\xec\x68"
    rb"\x48\x85\xc0\x0f\x84....\x48\x8b\x48\x30\x90?\x48\x85\xc9\x0f\x84....",
    rb"\x31\xc0\x31\xdb\xc3\x86....\x55\x48\x89\xe5\x48\x83\xec\x68"
    rb"\x48\x85\xc0\x0f\x84....\x48\x8b\x48\x30\x90?\x48\x85\xc9\x0f\x84....",
    b"\x31\xc0\x31\xdb\xc3",
    offset=0,
    desc="eligibility error nil (x64)",
    sig_anchor=b"\x49\x3b\x66\x10\x0f\x86",
    arch="x64",
)
CLI_GATE_ELIG_ERR_X64_1521 = CLI_GATE_ELIG_ERR_X64
# arm64 (legacy < 1.2.7):
#   cbnz x1,error ; cbz x0,eligible ; ldrb w1,[x0,#8] ; tbnz w1,#0,eligible ; bl + spills.
# Loading 1 into w1 makes tbnz always jump to eligible. Covers both Linux and macOS spill layouts.
CLI_GATE_ARM64 = Gate(
    rb"...\xb5...\xb4\x01\x20\x40\x39[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
    rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
    rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
    rb"...\xb5...\xb4\x21\x00\x80\x52[\x01\x21\x41\x61\x81\xa1\xc1\xe1].[\x00-\x07]\x37"
    rb"...[\x94-\x97](?:\xe0\x4b\x00\xf9\xe1\x33\x00\xf9\xe2\x43\x00\xf9"
    rb"|\xe0\x4f\x00\xf9\xe1\x33\x00\xf9\xe2\x47\x00\xf9\xe3\x2f\x00\xf9)",
    b"\x21\x00\x80\x52",
    offset=8,
    desc="eligibility screen off (arm64)",
    sig_anchor=b"\x01\x20\x40\x39",
    arch="arm64",
)
# arm64 (CLI 1.2.7 - 1.5.21): helper check inside IneligibilityFromResult using w4:
#   cbz x0,eligible ; ldrb w4,[x0,#8] ; tbnz w4,#0,eligible ; ldp x4,x5,[x0,#0x48]
CLI_GATE_ARM64_W4 = Gate(
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x04\x20\x40\x39"
    rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x24\x00\x80\x52"
    rb"[\x04\x24\x44\x64\x84\xa4\xc4\xe4].[\x00-\x07]\x37\x04\x94\x44\xa9",
    b"\x24\x00\x80\x52",
    offset=4,
    desc="eligibility screen off (arm64, w4)",
    sig_anchor=b"\x04\x20\x40\x39",
    arch="arm64",
)
# arm64 (CLI 1.2.7+, outer inline check in handleAuthResult.func1):
#   cbnz x1,? ; cbz x0,eligible ; ldrb w2,[x0,#8] ; tbnz w2,#0,eligible ; bl helper
CLI_GATE_ARM64_W2 = Gate(
    rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
    rb"\x02\x20\x40\x39[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
    rb"[\x01\x21\x41\x61\x81\xa1\xc1\xe1]..\xb5[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4"
    rb"\x22\x00\x80\x52[\x02\x22\x42\x62\x82\xa2\xc2\xe2].[\x00-\x07]\x37...[\x94-\x97]",
    b"\x22\x00\x80\x52",
    offset=8,
    desc="eligibility screen off (arm64, w2)",
    sig_anchor=b"\x02\x20\x40\x39",
    arch="arm64",
)
# arm64 (CLI 1.5.22+): IneligibilityFromResult recompiled from w4 to w8:
#   cbz x0,eligible ; ldrb w8,[x0,#8] ; tbnz w8,#0,eligible ; ldp x8,x9,[x0,#0x48]
CLI_GATE_ARM64_W8 = Gate(
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x08\x20\x40\x39"
    rb"[\x08\x28\x48\x68\x88\xa8\xc8\xe8].[\x00-\x07]\x37\x08\xa4\x44\xa9",
    rb"[\x00\x20\x40\x60\x80\xa0\xc0\xe0]..\xb4\x28\x00\x80\x52"
    rb"[\x08\x28\x48\x68\x88\xa8\xc8\xe8].[\x00-\x07]\x37\x08\xa4\x44\xa9",
    b"\x28\x00\x80\x52",
    offset=4,
    desc="eligibility screen off (arm64, w8)",
    sig_anchor=b"\x08\x20\x40\x39",
    arch="arm64",
)
# arm64 (CLI 1.5.x+): (*AuthStatus).EligibilityError entry -> return nil (X0=0, X1=0):
#   mov x0, xzr ; mov x1, xzr ; ret
CLI_GATE_ELIG_ERR_ARM64 = Gate(
    rb"\x90\x0b\x40\xf9\xff\x63\x30\xeb...\x54"
    rb"\xfe\x0f\x18\xf8\xfd\x83\x1f\xf8\xfd\x23\x00\xd1"
    rb"...\xb4\x02\x0c\x43\xa9...\xb4",
    rb"\xe0\x03\x1f\xaa\xe1\x03\x1f\xaa\xc0\x03\x5f\xd6"
    rb"\xfe\x0f\x18\xf8\xfd\x83\x1f\xf8\xfd\x23\x00\xd1"
    rb"...\xb4\x02\x0c\x43\xa9...\xb4",
    b"\xe0\x03\x1f\xaa\xe1\x03\x1f\xaa\xc0\x03\x5f\xd6",
    offset=0,
    desc="eligibility error nil (arm64)",
    sig_anchor=b"\x90\x0b\x40\xf9\xff\x63\x30\xeb",
    arch="arm64",
)

# Gate 2 (optional when present): embedded language_server (*PersonalAuthValidator).Validate
# inside monolithic agy binaries, used by `agy remote-control` Hub/browser view and `agy acp`.
CLI_EMBEDDED_AUTH_X64 = Gate(
    rb"\x80\x78\x08\x00\x74.\x48\x8b.\x24.\x48\x89.\x60",
    rb"\xc6\x40\x08\x01\x90\x90\x48\x8b.\x24.\x48\x89.\x60",
    b"\xc6\x40\x08\x01\x90\x90",
    offset=0,
    desc="embedded server hasValidAuth=true (x64)",
    sig_anchor=b"\x80\x78\x08\x00",
    arch="x64",
)
CLI_EMBEDDED_AUTH_ARM64 = Gate(
    rb"\x03\x20\x40\x39[\x03\x23\x43\x63\x83\xa3\xc3\xe3]..\x36(?:....){1,2}\x03\x10\x06\xa9",
    rb"\x23\x00\x80\x52\x03\x20\x00\x39(?:....){1,2}\x03\x10\x06\xa9",
    b"\x23\x00\x80\x52\x03\x20\x00\x39",
    offset=0,
    desc="embedded server hasValidAuth=true (arm64)",
    sig_anchor=b"\x03\x20\x40\x39",
    arch="arm64",
)
CLI_EMBEDDED_AUTH_GATE = MultiGate(
    CLI_EMBEDDED_AUTH_X64,
    CLI_EMBEDDED_AUTH_ARM64,
    desc="embedded language_server auth",
)

CLI_GATE_X64_ALL = MultiGate(
    CLI_GATE_X64,
    CLI_GATE_X64_RCX,
    CLI_GATE_ELIG_ERR_X64,
    desc="eligibility screen off (x64)",
)

CLI_GATE_ARM64_ALL = MultiGate(
    CLI_GATE_ARM64,
    CLI_GATE_ARM64_W2,
    CLI_GATE_ARM64_W4,
    CLI_GATE_ARM64_W8,
    CLI_GATE_ELIG_ERR_ARM64,
    desc="eligibility screen off (arm64)",
)

CLI_GATE = MultiGate(
    CLI_GATE_X64,
    CLI_GATE_X64_RCX,
    CLI_GATE_ELIG_ERR_X64,
    CLI_GATE_ARM64,
    CLI_GATE_ARM64_W2,
    CLI_GATE_ARM64_W4,
    CLI_GATE_ARM64_W8,
    CLI_GATE_ELIG_ERR_ARM64,
    desc="eligibility screen off",
)

ALL_GATES = [
    (CLI_GATE, "eligibility screen off"),
]

OPTIONAL_GATES = [
    (CLI_EMBEDDED_AUTH_GATE, "embedded language_server auth"),
]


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
    """Read-only bytes view for signature scanning (in-memory read on macOS to avoid
    CODESIGNING SIGKILL on signed Mach-O pages; zero-copy mmap elsewhere)."""
    with open(path, "rb") as f:
        with _scan_data(f) as data:
            yield data


def is_locked(path):
    """Return True on Windows when the target executable is locked by a running process.

    On POSIX, atomic replacement via os.replace succeeds even while a process is running.
    """
    if os.name != "nt":
        return False

    try:
        with open(path, "r+b"):
            return False
    except OSError:
        return True


def get_status(path):
    """Return ('patched' | 'partial' | 'unpatched' | 'unknown', None) without raising.
    Reports 'patched' only when all matched mandatory and optional gates are applied."""
    if not path or not os.path.isfile(path):
        return ("unknown", None)
    try:
        with _mapped(path) as d:
            states = []
            for gate, _ in ALL_GATES:
                try:
                    for state, _offsets, _g in gate.resolve_all(d):
                        states.append(state)
                except LookupError:
                    return ("unknown", None)
            for gate, _ in OPTIONAL_GATES:
                try:
                    for state, _offsets, _g in gate.resolve_all(d):
                        states.append(state)
                except LookupError:
                    pass
            if all(s == "patched" for s in states):
                return ("patched", None)
            if all(s == "unpatched" for s in states):
                return ("unpatched", None)
            return ("partial", None)
    except OSError:
        return ("unknown", None)


def is_already_patched(path):
    """Return True only when all applicable gates in the binary are patched."""
    return get_status(path)[0] == "patched"


def _make_backup(path, refresh_allowed=True):
    """Create or refresh <path>.agybak from a pristine unpatched binary.
    When refresh_allowed is False (partial or re-patch), any existing pristine backup is preserved."""
    bak = path + BAK_EXT
    if os.path.exists(bak):
        if filecmp.cmp(path, bak, shallow=False):
            return  # backup already matches this build
        if not refresh_allowed:
            warn(f"Backup already exists and differs from current binary; preserving {os.path.basename(bak)}")
            return
        info(f"Backup is stale (app updated) — refreshing {os.path.basename(path)}{BAK_EXT}")
    else:
        info(f"Creating backup -> {os.path.basename(path)}{BAK_EXT}")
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
            warn("Backup blocked by macOS flags, retrying after removing flags...")
            ensure_macos_writable(path)
            shutil.copy2(path, bak)
        else:
            raise
    fix_posix_permissions(bak)
    ok(f"Backup: {os.path.basename(bak)} ({format_bytes(file_size(bak))})")


def _copy_to_user_bin(path):
    from patcher.utils.file import get_posix_invoking_user_home
    user_home = get_posix_invoking_user_home()
    dest_dir = os.path.join(user_home, ".local", "bin") if user_home else os.path.expanduser("~/.local/bin")
    dest_path = os.path.join(dest_dir, "agy")
    if os.path.abspath(path) == os.path.abspath(dest_path):
        return
    info(f"Storing file in user system folder -> {dest_path}")
    try:
        os.makedirs(dest_dir, exist_ok=True)
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except Exception:
                pass
        shutil.copy2(path, dest_path)
        os.chmod(dest_path, 0o755)
        ok(f"File successfully copied to: {dest_path}")
    except Exception as e:
        warn(f"Could not copy file to {dest_path}: {e}")


def do_patch_agy(path):
    from patcher.cli import confirmed
    from patcher.utils.captcha import confirm_with_captcha

    if not path or not os.path.isfile(path):
        from patcher.cli import offer_download_and_block
        offer_download_and_block("Antigravity CLI")
        return

    hash_before = file_hash(path)
    info(f"Target: {color(path, COLOR_CYAN)}")
    hint(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}")
    print()

    write_success = False
    had_authenticode = False
    patches = []  # [(offset, gate), ...]
    for attempt in range(2):
        if is_locked(path):
            if attempt == 0:
                warn("Binary is locked (Antigravity CLI is running).")
                if confirmed("Would you like to automatically close running agy processes and retry?"):
                    terminate_processes(["agy"])
                    import time
                    time.sleep(1.5)
                    continue
            err("File is locked — close Antigravity CLI first.")
            return

        # Scan read-only view and close mmap before writing
        patches = []
        any_patched = False
        force_repatch = False
        try:
            with _mapped(path) as d:
                had_authenticode = _has_pe_authenticode(d)
                all_patched = True
                resolved_groups = []
                for gate_obj, gate_label in ALL_GATES:
                    try:
                        resolved_groups.append(gate_obj.resolve_all(d))
                    except LookupError as e:
                        err(f"{gate_label}: {e}")
                        handle_patch_failure()
                        return
                for gate_obj, _ in OPTIONAL_GATES:
                    try:
                        resolved_groups.append(gate_obj.resolve_all(d))
                    except LookupError:
                        pass

                for matches in resolved_groups:
                    for kind, offsets, g in matches:
                        if kind == "patched":
                            any_patched = True
                        if kind == "unpatched":
                            all_patched = False
                            for off in offsets:
                                patches.append((off, g))

                if all_patched:
                    hint("agy already patched (all gates).")
                    if not confirm_with_captcha("Apply patch anyway?"):
                        return
                    force_repatch = True
                    patches = []
                    for matches in resolved_groups:
                        for _kind, offsets, g in matches:
                            for off in offsets:
                                patches.append((off, g))
                elif any_patched:
                    hint("Partially patched — applying missing CLI gate(s).")
        except OSError as e:
            err(f"Read error: {e}")
            return

        if not patches:
            return

        try:
            _make_backup(path, refresh_allowed=not any_patched)
        except (PermissionError, OSError) as e:
            err(f"Backup error: {e}")
            if sys.platform == "darwin":
                hint("macOS blocked writing (Errno 1 Operation not permitted).")
                hint("Close Antigravity CLI, then re-run the patcher with sudo:")
                hint("  sudo python main.py   (or sudo ./Open_AG_Patcher)")
            else:
                hint("No write access — re-run as admin/root and close agy first.")
            handle_patch_failure()
            return

        try:
            source_path = path
            bak = path + BAK_EXT
            if force_repatch and os.path.isfile(bak) and file_size(bak) == file_size(path):
                if get_status(bak)[0] == "unpatched":
                    source_path = bak
                    patches = []
                    with _mapped(source_path) as bd:
                        for gate_obj, _ in ALL_GATES:
                            for _kind, offsets, g in gate_obj.resolve_all(bd):
                                for off in offsets:
                                    patches.append((off, g))
                        for gate_obj, _ in OPTIONAL_GATES:
                            try:
                                for _kind, offsets, g in gate_obj.resolve_all(bd):
                                    for off in offsets:
                                        patches.append((off, g))
                            except LookupError:
                                pass

            with open(source_path, "rb") as f:
                bdata = bytearray(f.read())

            bdata = apply_patches_to_data(bdata, patches)

            if sys.platform == "darwin":
                ensure_macos_writable(path)
            atomic_replace(path, bytes(bdata))

            write_success = True
            break
        except PermissionError as e:
            if attempt == 0:
                if sys.platform == "darwin":
                    warn(f"Write blocked by macOS (flags/owner): {e}")
                    ensure_macos_writable(path)
                    import time
                    time.sleep(0.5)
                    continue
                warn(f"Permission denied (file locked): {e}")
                if confirmed("Would you like to automatically close running agy processes and retry?"):
                    terminate_processes(["agy"])
                    import time
                    time.sleep(1.5)
                    continue
            err(f"Write error (Permission denied): {e}")
            if sys.platform == "darwin":
                hint("Close Antigravity CLI and re-run with sudo: sudo python main.py")
            handle_patch_failure()
            return
        except OSError as e:
            if e.errno in (errno.EPERM, errno.EACCES) and attempt == 0 and sys.platform == "darwin":
                warn(f"Write blocked by macOS (flags/owner): {e}")
                ensure_macos_writable(path)
                import time
                time.sleep(0.5)
                continue
            err(f"Write error: {e}")
            handle_patch_failure()
            return
        except Exception as e:
            err(f"Write error: {e}")
            handle_patch_failure()
            return

    if not write_success:
        handle_patch_failure()
        return

    hash_after = file_hash(path)
    resign_macos_bundle(path)
    resign_macos_binary(path)
    if os.name == "posix":
        _copy_to_user_bin(path)
    print()
    step("Patch agy binary", True, f"{len(patches)} gate(s)")
    print()
    panel_rows = [
        ("Target", os.path.basename(path)),
    ]
    for off, g in patches:
        panel_rows.append(("Gate", f"{g.desc} @ 0x{off:x}"))
    if hash_before and hash_after:
        panel_rows.append(("Before", f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append(("After", f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel("PATCH COMPLETE", panel_rows)
    if os.name == "nt" and had_authenticode:
        hint("Note: patching invalidates the Windows PE Authenticode signature (restore from .agybak if blocked by Smart App Control / AppLocker).")
    hint("Restart Antigravity CLI for the change to take effect.")


def do_restore_agy(path):
    from patcher.cli import confirmed

    if not os.path.isfile(path):
        err(f"Target is not a file: {path}")
        return

    bak = path + BAK_EXT
    if not os.path.exists(bak):
        warn(f"No backup for {os.path.basename(path)} (nothing to restore).")
        return

    status, _ = get_status(path)
    if status not in ("patched", "partial"):
        warn("agy is not patched — skipping restore (backup may be a different build).")
        if not confirmed("Restore from backup anyway?"):
            hint("Restore cancelled.")
            return

    if is_locked(path):
        err("Binary is locked — close Antigravity CLI first.")
        return

    if not confirmed("Restore agy from backup?"):
        hint("Restore cancelled.")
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
        err(f"Restore error: {e}")
        return

    hash_after = file_hash(path)
    resign_macos_bundle(path)
    resign_macos_binary(path)
    if os.name == "posix":
        _copy_to_user_bin(path)
    print()
    panel_rows = [("Target", os.path.basename(path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append(("Before", f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append(("After", f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel("RESTORE COMPLETE", panel_rows)
