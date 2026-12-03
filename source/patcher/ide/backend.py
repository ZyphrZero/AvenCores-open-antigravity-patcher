"""Bundled IDE extension (2.9+) backend patcher for ~/.gemini/bin/agy."""

from pathlib import Path
import shutil
import sys
import time

from patcher.agy.patcher import (
    CLI_GATE_ARM64_ALL,
    CLI_GATE_X64_ALL,
    get_orchestrator_status_from_bytes,
    transform_agy_orchestrator,
)
from patcher.i18n import t
from patcher.manager.patcher import MANAGER_GATE, MANAGER_GATE_X64
from patcher.utils.atomic import atomic_replace, atomic_write_text
from patcher.utils.console import err, info, ok
from patcher.utils.file import (
    ensure_macos_writable,
    fix_posix_permissions,
    resign_macos_binary,
)
from patcher.vscode.discovery import find_gemini_antigravity_binary
from patcher.vscode.patcher import MODERN_MARKER, _apply_part1


def bundled_loader(main_js):
    loader = Path(main_js).parent.parent / "extensions" / "agy" / "vscode" / "extension.js"
    return loader if loader.is_file() else None


def transform_backend(data):
    """Patch both eligibility gates in the agy backend binary:
    1) MANAGER_GATE (hasValidAuth=true for PersonalAuthValidator.Validate)
    2) Architecture-matched CLI_GATE (CLI/agent eligibility checks).

    Orchestrator role unlock is kept strictly separate from eligibility patching.
    """
    state, offset, auth_gate = MANAGER_GATE.resolve(data)
    gates = [(state, offset, auth_gate)]
    # Architecture is already established by the strict auth signature; scan only
    # the matching architecture's CLI sub-gates across 200+ MB binaries.
    cli_gate = CLI_GATE_X64_ALL if auth_gate is MANAGER_GATE_X64 else CLI_GATE_ARM64_ALL
    for c_state, offsets, concrete in cli_gate.resolve_all(data):
        gates.extend((c_state, off, concrete) for off in offsets)
    states = {s for s, _, _ in gates}
    status = (
        "patched"
        if states == {"patched"}
        else "unpatched"
        if states == {"unpatched"}
        else "partial"
    )
    if status == "patched":
        return data, status, []
    changed = bytearray(data)
    for g_state, off, gate in gates:
        if g_state == "unpatched":
            changed[off:off + len(gate.fix)] = gate.fix
    applied = [(off, gate.desc) for g_state, off, gate in gates if g_state == "unpatched"]
    return bytes(changed), status, applied


def _backend_matches_backup(original, current):
    """Return True if `current` is a valid eligibility and/or Orchestrator derivation of `original`."""
    if current == original:
        return True
    elig = transform_backend(original)[0]
    if current == elig:
        return True
    try:
        orch_only = transform_agy_orchestrator(original)[0]
        if current == orch_only:
            return True
        if current == transform_agy_orchestrator(elig)[0]:
            return True
    except (LookupError, ValueError):
        pass
    return False


def _loader_transform(data):
    content, state = _apply_part1(data.decode("utf-8"))
    if state == "not-found" or MODERN_MARKER not in content:
        raise ValueError("Bundled extension installer is unsupported; no files changed.")
    return content.encode("utf-8")


def _backup(path, original, suffix, transform, partial=False, is_backend=False):
    backup = Path(str(path) + suffix)
    if partial:
        if not backup.is_file():
            raise ValueError(f"Original backup missing or from another build: {backup}")
        bak_bytes = backup.read_bytes()
        if is_backend:
            if not _backend_matches_backup(bak_bytes, transform(original)):
                raise ValueError(f"Original backup missing or from another build: {backup}")
        elif transform(bak_bytes) != transform(original):
            raise ValueError(f"Original backup missing or from another build: {backup}")
        return
    if is_backend and get_orchestrator_status_from_bytes(original) in ("patched", "partial"):
        # Preserve pristine .agybak if user unlocked Orchestrator before running eligibility PATCH.
        if backup.is_file() and _backend_matches_backup(backup.read_bytes(), original):
            return
    if backup.exists() and backup.read_bytes() != original:
        archive = Path(str(backup) + "." + time.strftime("%Y%m%d-%H%M%S"))
        counter = 1
        while archive.exists():
            archive = Path(str(backup) + f".{time.time_ns()}.{counter}")
            counter += 1
        shutil.copy2(backup, archive)
        fix_posix_permissions(str(archive))
    if not backup.exists() or backup.read_bytes() != original:
        if sys.platform == "darwin":
            ensure_macos_writable(str(path))
        shutil.copy2(path, backup)
        fix_posix_permissions(str(backup))


def bundle_status(main_js):
    loader = bundled_loader(main_js)
    if loader is None:
        return {}
    binary = find_gemini_antigravity_binary()
    statuses = {
        "bundled installer": (
            "patched"
            if MODERN_MARKER in loader.read_text(encoding="utf-8")
            else "unpatched"
        )
    }
    try:
        statuses["agy backend"] = (
            transform_backend(Path(binary).read_bytes())[1] if binary else "missing"
        )
    except (OSError, LookupError, ValueError):
        statuses["agy backend"] = "unsupported"
    return statuses


def patch_backend_binary(binary_path):
    """Patch ~/.gemini/bin/agy with both MANAGER_GATE and CLI_GATE (shared by IDE & VS Code 1.12+)."""
    binary = Path(binary_path)
    original = binary.read_bytes()
    patched, state, gates = transform_backend(original)
    if state == "patched" and not Path(str(binary) + ".agybak").is_file():
        raise ValueError("Patched backend has no original .agybak; the installer guard requires this backup.")
    if patched != original:
        _backup(binary, original, ".agybak", lambda d: transform_backend(d)[0], partial=(state == "partial"), is_backend=True)
        if sys.platform == "darwin":
            ensure_macos_writable(str(binary))
        atomic_replace(str(binary), patched)
        fix_posix_permissions(str(binary))
        resign_macos_binary(str(binary))
        for offset, description in gates:
            info(t(f"Backend: {description} @ 0x{offset:x}", f"后端门控: {description} @ 0x{offset:x}"))
    return True


def patch_bundle(main_js):
    loader = bundled_loader(main_js)
    if loader is None:
        return True
    binary = find_gemini_antigravity_binary()
    if not binary:
        err(t(
            "Bundled backend is not installed. Start IDE once to download it, close IDE, then re-run the patch.",
            "尚未安装捆绑后端。请先启动一次 IDE 使其完成下载，完全关闭 IDE 后再重新运行补丁。",
        ))
        return False
    binary = Path(binary)
    try:
        # Validate all signatures before touching any file on disk.
        loader_data = loader.read_bytes()
        new_loader = _loader_transform(loader_data)
        original = binary.read_bytes()
        patched, state, gates = transform_backend(original)
        if state == "patched" and not Path(str(binary) + ".agybak").is_file():
            raise ValueError("Patched backend has no original .agybak; the installer guard requires this backup.")
        if patched != original:
            _backup(binary, original, ".agybak", lambda d: transform_backend(d)[0], partial=(state == "partial"), is_backend=True)
        if new_loader != loader_data:
            _backup(loader, loader_data, ".vscodebak", _loader_transform)
        if patched != original:
            if sys.platform == "darwin":
                ensure_macos_writable(str(binary))
            atomic_replace(str(binary), patched)
            fix_posix_permissions(str(binary))
            resign_macos_binary(str(binary))
            for offset, description in gates:
                info(t(f"Backend: {description} @ 0x{offset:x}", f"后端门控: {description} @ 0x{offset:x}"))
        if new_loader != loader_data:
            if sys.platform == "darwin":
                ensure_macos_writable(str(loader))
            atomic_write_text(str(loader), new_loader.decode("utf-8"))
            fix_posix_permissions(str(loader))
        ok(t(f"Bundled backend patched: {binary}", f"捆绑后端修补完成: {binary}"))
        ok(t(
            "Bundled installer keeps the patched backend (including background updates).",
            "内置加载器已注入防覆写保护（后台更新不会覆盖已修补后端）。",
        ))
        return True
    except (OSError, LookupError, ValueError) as exc:
        err(t(f"Bundled backend patch failed: {exc}", f"捆绑后端修补失败: {exc}"))
        return False


def restore_bundle(main_js):
    loader = bundled_loader(main_js)
    if loader is None:
        return True
    binary = find_gemini_antigravity_binary()
    try:
        changes = []
        for path, suffix, transform, is_bin in (
            (Path(binary) if binary else None, ".agybak", lambda d: transform_backend(d)[0], True),
            (loader, ".vscodebak", _loader_transform, False),
        ):
            if path is None:
                continue
            backup = Path(str(path) + suffix)
            if not backup.is_file():
                continue
            current, original = path.read_bytes(), backup.read_bytes()
            if current == original:
                continue
            if is_bin:
                if not _backend_matches_backup(original, current):
                    raise ValueError(f"Backup does not match current file: {path}")
            elif transform(original) != current:
                raise ValueError(f"Backup does not match current file: {path}")
            changes.append((path, backup, original, is_bin))
        for path, backup, original, is_bin in changes:
            if sys.platform == "darwin":
                ensure_macos_writable(str(path))
            atomic_replace(str(path), original, meta_source=str(backup), preserve_times=True)
            fix_posix_permissions(str(path))
            if is_bin:
                resign_macos_binary(str(path))
            ok(t(f"Restored: {path}", f"已还原: {path}"))
        return True
    except (OSError, LookupError, ValueError) as exc:
        err(t(f"Bundled backend restore failed: {exc}", f"捆绑后端还原失败: {exc}"))
        return False
