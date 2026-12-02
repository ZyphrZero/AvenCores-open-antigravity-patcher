import os
import sys
import re
import time
import shutil

from patcher.constants import (
    MIN_AG_VERSION,
)
from patcher.utils.console import (
    info,
    hint,
    ok,
    warn,
    err,
    step,
    print_panel,
)
from patcher.utils.update import handle_patch_failure
from patcher.utils.admin import terminate_processes
from patcher.utils.atomic import atomic_write_text
from patcher.utils.file import (
    file_hash,
    file_size,
    format_bytes,
    fix_posix_permissions,
    resign_macos_bundle,
    remove_macos_immutable_flags,
    remove_macos_quarantine,
    find_app_bundle,
)
from patcher.ide.discovery import (
    check_ag_version,
    parse_version_safe,
    VersionStatus,
)

IDE_RE = re.compile(r"(resetIsTierGCPTos\(\),)this\.[A-Za-z_$0-9]+\.isGoogleInternal")
IDE_DONE = "resetIsTierGCPTos(),true"


def _ide_cache_dirs():
    """VS Code CachedData / Code Cache dirs to drop after patching main.js, so the IDE
    recompiles the patched bytes instead of replaying a stale compile cache. The user-data
    folder is the product nameLong ('Antigravity IDE') under each OS's app-data root."""
    home = os.path.expanduser("~")
    if os.name == "nt":
        bases = [os.path.expandvars(p) for p in
                 (r"%USERPROFILE%\scoop\persist\antigravity-ide\data\user-data",
                  r"%APPDATA%\Antigravity IDE")]
    elif sys.platform == "darwin":
        bases = [os.path.join(home, "Library", "Application Support", "Antigravity IDE")]
    else:                                                  # Linux (respect XDG_CONFIG_HOME)
        cfg = os.environ.get("XDG_CONFIG_HOME") or os.path.join(home, ".config")
        bases = [os.path.join(cfg, "Antigravity IDE")]
    dirs = []
    for base in bases:
        dirs += [os.path.join(base, "CachedData"),
                 os.path.join(base, "Code Cache", "js")]
    return dirs


def apply_patches(content, ag_version=None):
    """Apply the isGoogleInternal -> true auth patch to IDE main.js content."""
    results = []
    already = is_already_patched(content)
    matches = [m.group(0) for m in IDE_RE.finditer(content)]
    new_content = IDE_RE.sub(r"\1true", content)
    applied = new_content != content

    if applied:
        detail = f"replaced {len(matches)} occurrences"
    elif already:
        detail = "already patched"
    else:
        detail = "pattern not found"

    results.append({
        "Name": "isGoogleInternal -> true (auth)",
        "Applied": True if (applied or already) else False,
        "Detail": detail,
    })
    return new_content, results


def is_already_patched(content):
    return IDE_DONE in content and not IDE_RE.search(content)


def _make_backup(path, content):
    """Save the pristine file of the current version, archiving older backups after IDE updates."""
    backup = path + ".bak"
    if IDE_DONE in content:
        if not os.path.isfile(backup):
            raise ValueError("Partially patched file has no original backup. Reinstall the IDE first.")
        return
    if os.path.exists(backup):
        if file_hash(path) == file_hash(backup):
            return
        archive = backup + "." + time.strftime("%Y%m%d-%H%M%S")
        candidate = archive
        counter = 1
        while os.path.exists(candidate):
            candidate = f"{archive}.{counter}"
            counter += 1
        shutil.copy2(backup, candidate)
        fix_posix_permissions(candidate)
        hint(f"Previous backup kept: {os.path.basename(candidate)}")
    shutil.copy2(path, backup)
    fix_posix_permissions(backup)
    ok(f"Backup: {os.path.basename(backup)} ({format_bytes(file_size(backup))})")


def warn_about_unsafe_backup(main_js_path, installed_version_str=None, current_content=None):
    backup_path = main_js_path + ".bak"
    if not os.path.exists(backup_path):
        return True, False

    backup_size = file_size(backup_path)
    current_size = file_size(main_js_path)
    warnings = []

    if backup_size <= 2048:
        try:
            with open(backup_path, "r", encoding="utf-8") as f:
                backup_content = f.read()
            if len(backup_content.strip()) <= 512:
                warnings.append(
                    f"backup size is only {format_bytes(backup_size)} and it looks almost empty"
                )
        except Exception as e:
            warn(f"Backup check error: {e}")
            return False, False
    elif backup_size < 4096 or (current_size > 0 and backup_size < current_size // 10):
        warnings.append(
            f"backup is much smaller than expected "
            f"({format_bytes(backup_size)} vs {format_bytes(current_size)})"
        )

    if not warnings:
        return True, False

    for warning in warnings:
        warn(f"Backup warning: {warning}")
    warn("Restoring this backup may break Antigravity IDE.")
    warn(f"Backup kept: {os.path.basename(backup_path)}")
    return True, True


def do_patch(main_js_path, show_search_line=False, interactive=True):
    from patcher.cli import confirmed
    from patcher.ide.backend import bundled_loader, patch_bundle

    if not main_js_path or not os.path.isfile(main_js_path):
        if not interactive:
            err("Antigravity IDE main.js not found.")
            return False
        from patcher.cli import offer_download_and_block
        offer_download_and_block("Antigravity IDE")
        return False

    ver_status, ver_str = check_ag_version(main_js_path)
    parsed_version = parse_version_safe(ver_str)

    if ver_status == VersionStatus.TOO_OLD:
        err(f"Unsupported version: {ver_str}")
        err(f"Minimum required: {MIN_AG_VERSION}")
        hint("Please update Antigravity IDE and try again.")
        if not interactive or not confirmed("Proceed anyway?"):
            return False
    elif ver_status == VersionStatus.NOT_FOUND:
        warn("Could not detect Antigravity IDE version.")
        if not interactive or not confirmed("Proceed without version check?"):
            return False
    elif ver_status == VersionStatus.PARSE_ERROR:
        warn(f"Could not parse version string: {ver_str}")
        if not interactive or not confirmed("Proceed anyway?"):
            return False
    # VersionStatus.OK — continue without prompting

    try:
        with open(main_js_path, "r", encoding="utf-8", newline="") as f:
            content = f.read()
    except Exception as e:
        err(f"Read error: {e}")
        return False

    current_is_patched = is_already_patched(content)

    if current_is_patched:
        ok("IDE auth file already patched — checking bundled backend.")
        has_loader = bundled_loader(main_js_path) is not None
        ok_bundle = patch_bundle(main_js_path)
        if has_loader and ok_bundle:
            resign_macos_bundle(main_js_path)
        return ok_bundle

    new_content, results = apply_patches(content, ag_version=parsed_version)
    if not any(r.get("Applied") for r in results):
        err("No patches applied: auth pattern not found. This IDE build is unsupported.")
        if interactive:
            handle_patch_failure()
        return False

    # --- Backup ---
    backup_path = main_js_path + ".bak"

    if not current_is_patched:
        info("Creating backup...")
        if sys.platform == "darwin":
            app_path = find_app_bundle(main_js_path)
            if app_path:
                remove_macos_immutable_flags(app_path)
                remove_macos_quarantine(app_path)
        try:
            _make_backup(main_js_path, content)
        except PermissionError as e:
            if sys.platform == "darwin":
                warn("Permission denied, retrying after removing flags...")
                app_path = find_app_bundle(main_js_path)
                if app_path:
                    remove_macos_immutable_flags(app_path)
                    remove_macos_quarantine(app_path)
                try:
                    _make_backup(main_js_path, content)
                except Exception as e2:
                    err(f"Backup error: {e2}")
                    return False
            else:
                err(f"Backup error: {e}")
                return False
        except Exception as e:
            err(f"Backup error: {e}")
            return False

    hash_before = file_hash(main_js_path)

    info("Applying patches...")
    print()

    applied = 0
    for r in results:
        if r.get("Applied"):
            applied += 1
        step(r["Name"], r.get("Applied", False), r.get("Detail", ""))
    print()

    if applied == 0:
        err("No patches applied.")
        if interactive:
            handle_patch_failure()
        return False

    write_success = False
    for attempt in range(2):
        try:
            atomic_write_text(main_js_path, new_content)
            fix_posix_permissions(main_js_path)
            write_success = True
            break
        except PermissionError as e:
            if attempt == 0:
                if sys.platform == "darwin":
                    warn("Permission denied, retrying after removing flags...")
                    app_path = find_app_bundle(main_js_path)
                    if app_path:
                        remove_macos_immutable_flags(app_path)
                        remove_macos_quarantine(app_path)
                    time.sleep(0.5)
                    continue
                warn(f"Permission denied (file locked): {e}")
                if interactive and confirmed("Would you like to automatically close running Antigravity processes and retry?"):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide"])
                    time.sleep(1.5)
                    continue
            err(f"Write error (Permission denied): {e}")
            if interactive:
                handle_patch_failure()
            return False
        except Exception as e:
            err(f"Write error: {e}")
            if interactive:
                handle_patch_failure()
            return False

    if not write_success:
        if interactive:
            handle_patch_failure()
        return False

    # Clear compiled VS Code JS caches (CachedData / Code Cache)
    info("Clearing IDE compile caches...")
    for c in _ide_cache_dirs():
        try:
            if os.path.isdir(c):
                shutil.rmtree(c, ignore_errors=True)
        except Exception:
            pass

    hash_after = file_hash(main_js_path)
    bundle_ok = patch_bundle(main_js_path)
    resign_macos_bundle(main_js_path)

    panel_rows = [
        ("Target", os.path.basename(main_js_path)),
        ("Patches", f"{applied}/{len(results)} applied"),
    ]
    if os.path.exists(backup_path):
        panel_rows.append(
            ("Backup", f"{os.path.basename(backup_path)} ({format_bytes(file_size(backup_path))})")
        )
    if hash_before and hash_after:
        panel_rows.append(("Before", f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append(("After", f"{hash_after[:8]}...{hash_after[56:]}"))
    panel_rows.append(("Done", time.strftime('%H:%M:%S')))
    print_panel("PATCH COMPLETE", panel_rows)
    hint("Restart Antigravity IDE and sign in.")
    return bundle_ok


def do_restore(main_js_path, show_search_line=False, interactive=True):
    from patcher.cli import confirmed
    from patcher.ide.backend import restore_bundle

    current_content = None
    try:
        with open(main_js_path, "r", encoding="utf-8", newline="") as f:
            current_content = f.read()
    except Exception:
        pass

    backup_ok, backup_has_warnings = warn_about_unsafe_backup(
        main_js_path, current_content=current_content
    )
    if not backup_ok:
        return False

    backup_path = main_js_path + ".bak"

    if not os.path.exists(backup_path):
        err(f"Backup file not found: {backup_path}")
        return False
    try:
        with open(backup_path, "r", encoding="utf-8", newline="") as f:
            data = f.read()
    except Exception as e:
        err(f"Could not read backup: {e}")
        return False

    backup_size = file_size(backup_path)
    if backup_size <= 2048:
        err("Backup looks too small — may be corrupted!")
        if not interactive or not confirmed("Restore anyway?"):
            hint("Restore cancelled.")
            return False

    if is_already_patched(data):
        warn("Backup itself appears to be patched!")
        if not interactive or not confirmed("Restore this patched backup?"):
            hint("Restore cancelled.")
            return False

    restore_question = "Restore this backup anyway?" if backup_has_warnings else "Restore backup?"
    if not interactive:
        patched_backup, _ = apply_patches(data)
        if backup_has_warnings or current_content not in (data, patched_backup):
            err("Backup does not match the current IDE file. Automatic restore cancelled.")
            return False
    elif not confirmed(restore_question):
        hint("Restore cancelled.")
        return False

    hash_before = file_hash(main_js_path)

    try:
        if sys.platform == "darwin":
            app_path = find_app_bundle(main_js_path)
            if app_path:
                remove_macos_immutable_flags(app_path)
                remove_macos_quarantine(app_path)
        atomic_write_text(main_js_path, data, meta_source=backup_path, preserve_times=True)
        fix_posix_permissions(main_js_path)
    except Exception as e:
        if sys.platform == "darwin":
            warn("Restore failed, retrying after removing flags...")
            app_path = find_app_bundle(main_js_path)
            if app_path:
                remove_macos_immutable_flags(app_path)
                remove_macos_quarantine(app_path)
            try:
                atomic_write_text(main_js_path, data, meta_source=backup_path, preserve_times=True)
                fix_posix_permissions(main_js_path)
            except Exception as e2:
                err(f"Restore error: {e2}")
                return False
        else:
            err(f"Restore error: {e}")
            return False

    hash_after = file_hash(main_js_path)
    bundle_ok = restore_bundle(main_js_path)
    resign_macos_bundle(main_js_path)

    panel_rows = [("Target", os.path.basename(main_js_path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append(("Before", f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append(("After", f"{hash_after[:8]}...{hash_after[56:]}"))
    panel_rows.append(("Done", time.strftime('%H:%M:%S')))
    print_panel("RESTORE COMPLETE", panel_rows)
    return bundle_ok
