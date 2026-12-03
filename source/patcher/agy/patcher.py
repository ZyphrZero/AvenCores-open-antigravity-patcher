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


class AtomicGateGroup:
    """Coupled sub-gates within one function that must all match and be patched together.

    If none of the sub-gates match, `LookupError` is raised so `OPTIONAL_GATES` can treat
    older builds without the target function as not applicable.  If only a subset matches
    (or a sub-gate matches more than once), `ValueError` is raised to prevent half-patching
    a refactored function.
    """

    def __init__(self, *gates, desc="", arch=None):
        self.gates = gates
        self.desc = desc
        self.arch = arch

    def resolve_all(self, data):
        detected_arch = _detect_binary_arch(data)
        if detected_arch and self.arch and self.arch != detected_arch:
            raise LookupError("architecture mismatch")
        results = []
        missing = []
        for g in self.gates:
            try:
                kind, offsets, concrete = g.resolve(data)
                if len(offsets) != 1:
                    raise ValueError(
                        f"{concrete.desc}: expected 1 match, found {len(offsets)}"
                    )
                results.append((kind, offsets, concrete))
            except LookupError as exc:
                missing.append(exc)
        if missing:
            if len(missing) == len(self.gates):
                raise missing[0]
            raise ValueError(
                f"{self.desc}: incomplete signature match ({len(results)}/{len(self.gates)} sub-gates)"
            )
        return results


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
                matches.extend(g.resolve_all(data))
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

# Gate 3 (optional when present): CLI Orchestrator role candidate unlock
# (`jetski/cli/store/store.newOrchestratorRole`).  Partitions eligible catalogue models
# into two disjoint passes: pass 0 collects `base == allowed[0]` (preserving Google's
# default role model and effort selection), and pass 1 collects `base != allowed[0]`
# (offering every other eligible model in both Orchestrator and Executor pickers without
# duplicates while keeping Custom/BYOM/coordinator exclusions intact).
CLI_ORCH_HEAD_X64 = Gate(
    rb"\x48\x89\xda\x31\xff\xeb\x0c"
    rb"\x48\x83\xc3\x10\x48\xff\xc7\x0f\x1f\x44\x00\x00"
    rb"\x48\x39\xf9\x0f\x8e\x09\x04\x00\x00\x48\x89\xbc\x24\xe0\x00\x00\x00",
    rb"\x48\x89\xda\x31\xff\xeb\x0c"
    rb"\xb9\x02\x00\x00\x00\x48\xff\xc7\x0f\x1f\x40\x00"
    rb"\x48\x39\xf9\x0f\x8e\x09\x04\x00\x00\x48\x89\xbc\x24\xe0\x00\x00\x00",
    b"\xb9\x02\x00\x00\x00\x48\xff\xc7\x0f\x1f\x40\x00",
    offset=7,
    desc="orchestrator role loop 2-pass (x64)",
    sig_anchor=b"\x48\x83\xc3\x10\x48\xff\xc7\x0f\x1f\x44\x00\x00",
    arch="x64",
)
CLI_ORCH_SEEN_X64 = Gate(
    rb"\x49\xc7\xc3\xff\xff\xff\xff\x4d\x85\xdb\x41\x0f\x9d\xc3\x45\x84\xdb"
    rb"\x0f\x85\xbb\xfe\xff\xff\x4c\x8b\x18\x4c\x8b\x60\x08",
    rb"\x49\xc7\xc3\xff\xff\xff\xff\x4d\x85\xdb\x41\x0f\x9d\xc3\x45\x84\xdb"
    rb"\x0f\x1f\x44\x00\x00\x90\x4c\x8b\x18\x4c\x8b\x60\x08",
    b"\x0f\x1f\x44\x00\x00\x90",
    offset=17,
    desc="orchestrator role dedup bypass (x64)",
    sig_anchor=b"\x0f\x85\xbb\xfe\xff\xff",
    arch="x64",
)
CLI_ORCH_CMP_X64 = Gate(
    rb"\x48\x8b\x94\x24\xd8\x00\x00\x00\x48\x39\xd3\x74\x04\x31\xc0\xeb\x10"
    rb"\x48\x89\xd9\x48\x8b\x9c\x24\x68\x02\x00\x00\xe8...."
    rb"\x84\xc0\x0f\x84\x72\xfe\xff\xff\x48\x8b\x8c\x24\xc0\x02\x00\x00",
    rb"\x48\x8b\x94\x24\xd8\x00\x00\x00\x48\x39\xd3\x74\x04\x31\xc0\xeb\x10"
    rb"\x48\x89\xd9\x48\x8b\x9c\x24\x68\x02\x00\x00\xe8...."
    rb"\x3a\x85\x40\xfe\xff\xff\x74\x97\x48\x8b\x8c\x24\xc0\x02\x00\x00",
    b"\x3a\x85\x40\xfe\xff\xff\x74\x97",
    offset=33,
    desc="orchestrator role partition filter (x64)",
    sig_anchor=b"\x84\xc0\x0f\x84\x72\xfe\xff\xff",
    arch="x64",
)
CLI_ORCH_X64 = AtomicGateGroup(
    CLI_ORCH_HEAD_X64,
    CLI_ORCH_SEEN_X64,
    CLI_ORCH_CMP_X64,
    desc="orchestrator role unlock (x64)",
    arch="x64",
)

_ARM64_ORCH_HEAD_ORIG = bytes.fromhex(
    "21400091c60400915f0006eb6d110054"
    "272040a968ffffb4e68300f9e15b01f9"
    "e87700f9e74301f9e9031faa02000014"
    "290500913f0106ebea0300546a10098b"
)
_ARM64_ORCH_HEAD_FIX = bytes.fromhex(
    "420080d2c60400915f0006eb6d110054"
    "272040a91f2003d5e68300f9e15b01f9"
    "e87700f9e74301f92500001400008052"
    "e68340f91f00066b6004005451000014"
)
CLI_ORCH_HEAD_ARM64 = Gate(
    re.escape(_ARM64_ORCH_HEAD_ORIG),
    re.escape(_ARM64_ORCH_HEAD_FIX),
    _ARM64_ORCH_HEAD_FIX,
    offset=0,
    desc="orchestrator role loop & trampoline (arm64)",
    sig_anchor=_ARM64_ORCH_HEAD_ORIG[:12],
    arch="arm64",
)
CLI_ORCH_CMP1_ARM64 = Gate(
    rb"\xe3\x77\x40\xf9\x5f\x00\x03\xeb\xa1\xfa\xff\x54\xe1\x43\x41\xf9...[\x94-\x97]",
    rb"\xe3\x77\x40\xf9\x5f\x00\x03\xeb\xe1\xf5\xff\x54\xe1\x43\x41\xf9...[\x94-\x97]",
    b"\xe1\xf5\xff\x54",
    offset=8,
    desc="orchestrator role len mismatch branch (arm64)",
    sig_anchor=b"\xa1\xfa\xff\x54",
    arch="arm64",
)
CLI_ORCH_CMP2_ARM64 = Gate(
    rb"\xe1\x43\x41\xf9...[\x94-\x97]\x40\xfa\x07\x36\xfb\x23\x0b\x91\x60\x17\x40\xa9",
    rb"\xe1\x43\x41\xf9...[\x94-\x97]\xad\xff\xff\x17\xfb\x23\x0b\x91\x60\x17\x40\xa9",
    b"\xad\xff\xff\x17",
    offset=8,
    desc="orchestrator role memequal branch (arm64)",
    sig_anchor=b"\x40\xfa\x07\x36",
    arch="arm64",
)
CLI_ORCH_ARM64 = AtomicGateGroup(
    CLI_ORCH_HEAD_ARM64,
    CLI_ORCH_CMP1_ARM64,
    CLI_ORCH_CMP2_ARM64,
    desc="orchestrator role unlock (arm64)",
    arch="arm64",
)
CLI_ORCH_GATE = MultiGate(
    CLI_ORCH_X64,
    CLI_ORCH_ARM64,
    desc="orchestrator role unlock",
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


def get_status_from_bytes(data):
    """Return eligibility-gate status ('patched' | 'partial' | 'unpatched' | 'unknown') on bytes/mmap."""
    states = []
    for gate, _ in ALL_GATES:
        try:
            for state, _offsets, _g in gate.resolve_all(data):
                states.append(state)
        except (LookupError, ValueError):
            return "unknown"
    for gate, _ in OPTIONAL_GATES:
        try:
            for state, _offsets, _g in gate.resolve_all(data):
                states.append(state)
        except LookupError:
            pass
        except ValueError:
            return "unknown"
    if all(s == "patched" for s in states):
        return "patched"
    if all(s == "unpatched" for s in states):
        return "unpatched"
    return "partial"


def get_orchestrator_status_from_bytes(data):
    """Return independent Orchestrator unlock status on agy bytes/mmap:
    'patched' | 'partial' | 'unpatched' | 'not_applicable' | 'unknown'."""
    states = []
    try:
        for state, _offsets, _g in CLI_ORCH_GATE.resolve_all(data):
            states.append(state)
    except LookupError:
        pass
    except ValueError:
        return "unknown"

    try:
        ui_state = renderer_role_state(data)
    except ValueError:
        return "unknown"
    if ui_state != "not_applicable":
        states.append(ui_state)

    if not states:
        return "not_applicable"
    if all(s == "patched" for s in states):
        return "patched"
    if all(s == "unpatched" for s in states):
        return "unpatched"
    return "partial"


def get_orchestrator_status(path):
    """Return independent Orchestrator unlock status for an agy binary path."""
    if not path or not os.path.isfile(path):
        return "unknown"
    try:
        with _mapped(path) as d:
            return get_orchestrator_status_from_bytes(d)
    except OSError:
        return "unknown"


def get_detailed_status(path):
    """Return both eligibility and independent Orchestrator status in a single binary scan."""
    res = {"status": "unknown", "orch_state": "unknown"}
    if not path or not os.path.isfile(path):
        return res
    try:
        with _mapped(path) as d:
            res["status"] = get_status_from_bytes(d)
            res["orch_state"] = get_orchestrator_status_from_bytes(d)
    except OSError:
        pass
    return res


def transform_agy_orchestrator(data):
    """Apply only Orchestrator role unlock gates (Go CLI + embedded Hub UI) to `data`.

    Returns `(updated_bytes, prev_status, applied)` where:
      - `prev_status` is `'unpatched' | 'partial' | 'patched' | 'not_applicable'`;
      - `applied` is `[(offset, description), ...]`.
    Raises `ValueError` on corrupted/incomplete Orchestrator gate signatures.
    """
    gates = []
    try:
        for state, offsets, concrete in CLI_ORCH_GATE.resolve_all(data):
            gates.extend((state, off, concrete) for off in offsets)
    except LookupError:
        pass

    ui_state = renderer_role_state(data)
    states = [s for s, _, _ in gates]
    if ui_state != "not_applicable":
        states.append(ui_state)

    if not states:
        return data, "not_applicable", []

    if all(s == "patched" for s in states):
        return data, "patched", []
    prev_status = "unpatched" if all(s == "unpatched" for s in states) else "partial"

    changed = bytearray(data)
    applied = []
    for g_state, off, gate in gates:
        if g_state == "unpatched":
            changed[off : off + len(gate.fix)] = gate.fix
            applied.append((off, gate.desc))
    if ui_state in ("unpatched", "partial"):
        changed, ui_applied, ui_spans = apply_renderer_role_patch(changed)
        if ui_applied == "applied" and ui_spans:
            applied.append((ui_spans[1][0], RENDERER_ROLE_DESC))
    return bytes(changed), prev_status, applied


def get_status(path):
    """Return ('patched' | 'partial' | 'unpatched' | 'unknown', None) for eligibility gates only."""
    if not path or not os.path.isfile(path):
        return ("unknown", None)
    try:
        with _mapped(path) as d:
            return (get_status_from_bytes(d), None)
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
            warn(t(
                f"Backup already exists and differs from current binary; preserving {os.path.basename(bak)}",
                f"备份文件已存在且与当前二进制不同，保留纯净备份 {os.path.basename(bak)}",
            ))
            return
        info(t(
            f"Backup is stale (app updated) — refreshing {os.path.basename(path)}{BAK_EXT}",
            f"检测到 CLI 已更新，正在刷新备份 -> {os.path.basename(path)}{BAK_EXT}",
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


def _copy_to_user_bin(path):
    from patcher.utils.file import get_posix_invoking_user_home
    user_home = get_posix_invoking_user_home()
    dest_dir = os.path.join(user_home, ".local", "bin") if user_home else os.path.expanduser("~/.local/bin")
    dest_path = os.path.join(dest_dir, "agy")
    if os.path.abspath(path) == os.path.abspath(dest_path):
        return
    info(t(f"Storing file in user system folder -> {dest_path}", f"正在同步复制至用户可执行目录 -> {dest_path}"))
    try:
        os.makedirs(dest_dir, exist_ok=True)
        if os.path.exists(dest_path):
            try:
                os.remove(dest_path)
            except Exception:
                pass
        shutil.copy2(path, dest_path)
        os.chmod(dest_path, 0o755)
        ok(t(f"File successfully copied to: {dest_path}", f"文件已成功复制至: {dest_path}"))
    except Exception as e:
        warn(t(f"Could not copy file to {dest_path}: {e}", f"无法复制文件至 {dest_path}: {e}"))


def do_patch_agy(path):
    from patcher.cli import confirmed
    from patcher.utils.captcha import confirm_with_captcha

    if not path or not os.path.isfile(path):
        from patcher.cli import offer_download_and_block
        offer_download_and_block("Antigravity CLI")
        return

    hash_before = file_hash(path)
    info(t(f"Target: {color(path, COLOR_CYAN)}", f"目标路径: {color(path, COLOR_CYAN)}"))
    hint(t(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}", f"文件大小: {color(format_bytes(file_size(path)), COLOR_CYAN)}"))
    print()

    write_success = False
    had_authenticode = False
    patches = []  # [(offset, gate), ...]
    for attempt in range(2):
        if is_locked(path):
            if attempt == 0:
                warn(t("Binary is locked (Antigravity CLI is running).", "二进制文件被占用（Antigravity CLI 正在运行）。"))
                if confirmed(t("Would you like to automatically close running agy processes and retry?", "是否自动关闭正在运行的 agy 进程并重试？")):
                    terminate_processes(["agy"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t("File is locked — close Antigravity CLI first.", "文件仍被占用 — 请先关闭 Antigravity CLI。"))
            return

        # Scan read-only view and close mmap before writing
        patches = []
        any_patched = False
        force_repatch = False
        orch_state = "not_applicable"
        try:
            with _mapped(path) as d:
                had_authenticode = _has_pe_authenticode(d)
                orch_state = get_orchestrator_status_from_bytes(d)
                all_patched = True
                resolved_groups = []
                for gate_obj, gate_label in ALL_GATES:
                    try:
                        resolved_groups.append(gate_obj.resolve_all(d))
                    except (LookupError, ValueError) as e:
                        err(f"{gate_label}: {e}")
                        handle_patch_failure()
                        return
                for gate_obj, gate_label in OPTIONAL_GATES:
                    try:
                        resolved_groups.append(gate_obj.resolve_all(d))
                    except LookupError:
                        pass
                    except ValueError as e:
                        err(f"{gate_label}: {e}")
                        handle_patch_failure()
                        return

                for matches in resolved_groups:
                    for kind, offsets, g in matches:
                        if kind == "patched":
                            any_patched = True
                        if kind == "unpatched":
                            all_patched = False
                            for off in offsets:
                                patches.append((off, g))

                if all_patched:
                    hint(t("agy already patched (all gates).", "agy 已打补丁（全部门控均已生效）。"))
                    if not confirm_with_captcha(t("Apply patch anyway?", "是否仍然重新应用补丁？")):
                        return
                    force_repatch = True
                    patches = []
                    for matches in resolved_groups:
                        for _kind, offsets, g in matches:
                            for off in offsets:
                                patches.append((off, g))
                elif any_patched:
                    hint(t("Partially patched — applying missing CLI gate(s).", "检测到半补丁状态 — 正在补齐缺失的 CLI 门控。"))
        except OSError as e:
            err(t(f"Read error: {e}", f"读取文件失败: {e}"))
            return

        if not patches:
            return

        # Only refresh .agybak when neither eligibility nor Orchestrator gates were previously applied.
        refresh_backup = (not any_patched and orch_state in ("unpatched", "not_applicable"))
        try:
            _make_backup(path, refresh_allowed=refresh_backup)
        except (PermissionError, OSError) as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            if sys.platform == "darwin":
                hint(t("macOS blocked writing (Errno 1 Operation not permitted).", "macOS 阻止了写入操作 (Errno 1 Operation not permitted)。"))
                hint(t("Close Antigravity CLI, then re-run the patcher with sudo:", "请先关闭 Antigravity CLI，再使用 sudo 重新运行补丁工具："))
                hint("  sudo python main.py   (or sudo ./Open_AG_Patcher)")
            else:
                hint(t("No write access — re-run as admin/root and close agy first.", "无写入权限 — 请先关闭 agy 并以管理员/root 身份重新运行。"))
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
                    warn(t(f"Write blocked by macOS (flags/owner): {e}", f"macOS 阻止写入（锁定标志/属主）: {e}"))
                    ensure_macos_writable(path)
                    import time
                    time.sleep(0.5)
                    continue
                warn(t(f"Permission denied (file locked): {e}", f"权限被拒绝（文件被占用）: {e}"))
                if confirmed(t("Would you like to automatically close running agy processes and retry?", "是否自动关闭正在运行的 agy 进程并重试？")):
                    terminate_processes(["agy"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t(f"Write error (Permission denied): {e}", f"写入失败（权限不足）: {e}"))
            if sys.platform == "darwin":
                hint(t("Close Antigravity CLI and re-run with sudo: sudo python main.py", "请先关闭 Antigravity CLI 并使用 sudo 重试: sudo python main.py"))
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
    if os.name == "posix":
        _copy_to_user_bin(path)
    print()
    step(t("Patch agy binary", "修补 agy 二进制文件"), True, t(f"{len(patches)} gate(s)", f"共应用 {len(patches)} 处门控"))
    print()
    panel_rows = [
        (t("Target", "目标文件"), os.path.basename(path)),
    ]
    for off, g in patches:
        panel_rows.append((t("Gate", "已修补门控"), f"{g.desc} @ 0x{off:x}"))
    if hash_before and hash_after:
        panel_rows.append((t("Before", "修补前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "修补后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("PATCH COMPLETE", "补丁修补完成"), panel_rows)
    if os.name == "nt" and had_authenticode:
        hint(t(
            "Note: patching invalidates the Windows PE Authenticode signature (restore from .agybak if blocked by Smart App Control / AppLocker).",
            "提示：字节修补会使原 Windows PE Authenticode 签名失效（若受 Smart App Control / AppLocker 拦截，可通过 .agybak 还原）。",
        ))
    hint(t("Restart Antigravity CLI for the change to take effect.", "请重启 Antigravity CLI 使修改生效。"))


def do_patch_agy_orchestrator(path, copy_to_user_bin=True):
    """Independently unlock Orchestrator role selection in agy (Go CLI + embedded Hub UI)."""
    from patcher.cli import confirmed
    from patcher.utils.captcha import confirm_with_captcha

    if not path or not os.path.isfile(path):
        err(t("Antigravity CLI (agy) path is not set or not found.", "未设置或未找到 Antigravity CLI (agy) 路径。"))
        return False

    hash_before = file_hash(path)
    info(t(f"Target: {color(path, COLOR_CYAN)}", f"目标路径: {color(path, COLOR_CYAN)}"))
    hint(t(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}", f"文件大小: {color(format_bytes(file_size(path)), COLOR_CYAN)}"))
    print()

    write_success = False
    had_authenticode = False
    applied = []
    for attempt in range(2):
        if is_locked(path):
            if attempt == 0:
                warn(t("Binary is locked (Antigravity CLI is running).", "二进制文件被占用（Antigravity CLI 正在运行）。"))
                if confirmed(t("Would you like to automatically close running agy processes and retry?", "是否自动关闭正在运行的 agy 进程并重试？")):
                    terminate_processes(["agy"])
                    import time
                    time.sleep(1.5)
                    continue
            err(t("File is locked — close Antigravity CLI first.", "文件仍被占用 — 请先关闭 Antigravity CLI。"))
            return False

        try:
            with _mapped(path) as d:
                had_authenticode = _has_pe_authenticode(d)
                orch_state = get_orchestrator_status_from_bytes(d)
                elig_status = get_status_from_bytes(d)
        except OSError as e:
            err(t(f"Read error: {e}", f"读取文件失败: {e}"))
            return False

        if orch_state == "not_applicable":
            hint(t(
                "This agy build does not contain Orchestrator role gates (nothing to unlock).",
                "当前 agy 构建不含 Orchestrator 角色门控（无需解限）。",
            ))
            return True
        if orch_state == "unknown":
            err(t(
                "Unsupported Orchestrator gate layout in this agy binary; refusing to modify.",
                "当前 agy 二进制中的 Orchestrator 门控结构不匹配，已中止修改。",
            ))
            handle_patch_failure()
            return False
        if orch_state == "patched":
            hint(t("agy Orchestrator roles are already unlocked.", "agy 的 Orchestrator 角色限制已解除。"))
            if not confirm_with_captcha(t("Re-apply Orchestrator unlock anyway?", "是否仍然重新应用 Orchestrator 解限？")):
                return True
            ok(t("Orchestrator roles already unlocked (no bytes changed).", "Orchestrator 角色限制已处于解限状态（文件无需变更）。"))
            return True
        if orch_state == "partial":
            hint(t("Partially unlocked — completing missing Orchestrator gate(s).", "检测到部分解限状态 — 正在补齐缺失的 Orchestrator 门控。"))

        refresh_backup = (elig_status == "unpatched" and orch_state == "unpatched")
        try:
            _make_backup(path, refresh_allowed=refresh_backup)
        except (PermissionError, OSError) as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            handle_patch_failure()
            return False

        try:
            with open(path, "rb") as f:
                orig = f.read()
            patched_bytes, _prev, applied = transform_agy_orchestrator(orig)
            if len(patched_bytes) != len(orig):
                raise RuntimeError(f"binary size changed ({len(orig)} -> {len(patched_bytes)})")
            if sys.platform == "darwin":
                ensure_macos_writable(path)
            atomic_replace(path, patched_bytes)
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
                if confirmed(t("Would you like to automatically close running agy processes and retry?", "是否自动关闭正在运行的 agy 进程并重试？")):
                    terminate_processes(["agy"])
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
    if os.name == "posix" and copy_to_user_bin:
        _copy_to_user_bin(path)
    print()
    step(t("Unlock Orchestrator roles", "解除 Orchestrator 角色限制"), True, t(f"{len(applied)} item(s)", f"共应用 {len(applied)} 项"))
    print()
    panel_rows = [(t("Target", "目标文件"), os.path.basename(path))]
    for off, desc in applied:
        panel_rows.append((t("Orchestrator", "编排器门控"), f"{desc} @ 0x{off:x}"))
    if hash_before and hash_after:
        panel_rows.append((t("Before", "修补前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "修补后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("ORCHESTRATOR UNLOCK COMPLETE", "Orchestrator 解限完成"), panel_rows)
    if os.name == "nt" and had_authenticode:
        hint(t(
            "Note: patching invalidates the Windows PE Authenticode signature (restore from .agybak if blocked by Smart App Control / AppLocker).",
            "提示：字节修补会使原 Windows PE Authenticode 签名失效（若受 Smart App Control / AppLocker 拦截，可通过 .agybak 还原）。",
        ))
    hint(t("Restart Antigravity CLI for the change to take effect.", "请重启 Antigravity CLI 使修改生效。"))
    return True


def do_restore_agy(path):
    from patcher.cli import confirmed

    if not os.path.isfile(path):
        err(t(f"Target is not a file: {path}", f"目标不是有效文件: {path}"))
        return

    bak = path + BAK_EXT
    if not os.path.exists(bak):
        warn(t(f"No backup for {os.path.basename(path)} (nothing to restore).", f"未找到 {os.path.basename(path)} 的备份文件（无需还原）。"))
        return

    status, _ = get_status(path)
    orch_status = get_orchestrator_status(path)
    if status not in ("patched", "partial") and orch_status not in ("patched", "partial"):
        warn(t("agy is not patched — skipping restore (backup may be a different build).", "agy 当前未打补丁或解限 — 默认跳过还原（备份可能属于其他构建版本）。"))
        if not confirmed(t("Restore from backup anyway?", "是否仍然强制从备份还原？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return

    if is_locked(path):
        err(t("Binary is locked — close Antigravity CLI first.", "二进制文件被占用 — 请先关闭 Antigravity CLI。"))
        return

    if not confirmed(t("Restore agy from backup?", "确认从备份还原 agy？")):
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
    if os.name == "posix":
        _copy_to_user_bin(path)
    print()
    panel_rows = [(t("Target", "目标文件"), os.path.basename(path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append((t("Before", "还原前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "还原后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("RESTORE COMPLETE", "备份还原完成"), panel_rows)
