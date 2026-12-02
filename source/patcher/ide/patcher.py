import os
import sys
import re
import time
import shutil

from patcher.constants import (
    MIN_AG_VERSION,
)
from patcher.i18n import t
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
        detail = t(f"replaced {len(matches)} occurrences", f"已替换 {len(matches)} 处匹配")
    elif already:
        detail = t("already patched", "已打补丁")
    else:
        detail = t("pattern not found", "未找到特征模式")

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
        hint(t(f"Previous backup kept: {os.path.basename(candidate)}", f"已归档保留旧版备份: {os.path.basename(candidate)}"))
    shutil.copy2(path, backup)
    fix_posix_permissions(backup)
    ok(t(f"Backup: {os.path.basename(backup)} ({format_bytes(file_size(backup))})", f"已创建备份: {os.path.basename(backup)} ({format_bytes(file_size(backup))})"))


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
                warnings.append(t(
                    f"backup size is only {format_bytes(backup_size)} and it looks almost empty",
                    f"备份文件大小仅为 {format_bytes(backup_size)}，内容几乎为空",
                ))
        except Exception as e:
            warn(t(f"Backup check error: {e}", f"备份检查出错: {e}"))
            return False, False
    elif backup_size < 4096 or (current_size > 0 and backup_size < current_size // 10):
        warnings.append(t(
            f"backup is much smaller than expected ({format_bytes(backup_size)} vs {format_bytes(current_size)})",
            f"备份体积远小于预期 ({format_bytes(backup_size)} vs {format_bytes(current_size)})",
        ))

    if not warnings:
        return True, False

    for warning in warnings:
        warn(t(f"Backup warning: {warning}", f"备份警告: {warning}"))
    warn(t("Restoring this backup may break Antigravity IDE.", "恢复此备份可能导致 Antigravity IDE 无法正常启动。"))
    warn(t(f"Backup kept: {os.path.basename(backup_path)}", f"保留备份文件: {os.path.basename(backup_path)}"))
    return True, True


def do_patch(main_js_path, show_search_line=False, interactive=True):
    from patcher.cli import confirmed
    from patcher.ide.backend import bundled_loader, patch_bundle

    if not main_js_path or not os.path.isfile(main_js_path):
        if not interactive:
            err(t("Antigravity IDE main.js not found.", "未找到 Antigravity IDE 的 main.js 文件。"))
            return False
        from patcher.cli import offer_download_and_block
        offer_download_and_block("Antigravity IDE")
        return False

    ver_status, ver_str = check_ag_version(main_js_path)
    parsed_version = parse_version_safe(ver_str)

    if ver_status == VersionStatus.TOO_OLD:
        err(t(f"Unsupported version: {ver_str}", f"不支持的版本: {ver_str}"))
        err(t(f"Minimum required: {MIN_AG_VERSION}", f"最低支持版本: {MIN_AG_VERSION}"))
        hint(t("Please update Antigravity IDE and try again.", "请升级 Antigravity IDE 后重试。"))
        if not interactive or not confirmed(t("Proceed anyway?", "是否仍然强制继续？")):
            return False
    elif ver_status == VersionStatus.NOT_FOUND:
        warn(t("Could not detect Antigravity IDE version.", "无法检测到 Antigravity IDE 版本号。"))
        if not interactive or not confirmed(t("Proceed without version check?", "是否跳过版本检查继续执行？")):
            return False
    elif ver_status == VersionStatus.PARSE_ERROR:
        warn(t(f"Could not parse version string: {ver_str}", f"无法解析版本号字符串: {ver_str}"))
        if not interactive or not confirmed(t("Proceed anyway?", "是否仍然继续？")):
            return False
    # VersionStatus.OK — continue without prompting

    try:
        with open(main_js_path, "r", encoding="utf-8", newline="") as f:
            content = f.read()
    except Exception as e:
        err(t(f"Read error: {e}", f"读取文件失败: {e}"))
        return False

    current_is_patched = is_already_patched(content)

    if current_is_patched:
        ok(t("IDE auth file already patched — checking bundled backend.", "IDE 主认证文件已打补丁 — 正在检查捆绑后端状态。"))
        has_loader = bundled_loader(main_js_path) is not None
        ok_bundle = patch_bundle(main_js_path)
        if has_loader and ok_bundle:
            resign_macos_bundle(main_js_path)
        return ok_bundle

    new_content, results = apply_patches(content, ag_version=parsed_version)
    if not any(r.get("Applied") for r in results):
        err(t("No patches applied: auth pattern not found. This IDE build is unsupported.", "未应用任何补丁：未匹配到认证特征，当前 IDE 构建暂不支持。"))
        if interactive:
            handle_patch_failure()
        return False

    # --- Backup ---
    backup_path = main_js_path + ".bak"

    if not current_is_patched:
        info(t("Creating backup...", "正在创建原始文件备份..."))
        if sys.platform == "darwin":
            app_path = find_app_bundle(main_js_path)
            if app_path:
                remove_macos_immutable_flags(app_path)
                remove_macos_quarantine(app_path)
        try:
            _make_backup(main_js_path, content)
        except PermissionError as e:
            if sys.platform == "darwin":
                warn(t("Permission denied, retrying after removing flags...", "权限被拒绝，正在清除锁定标志后重试..."))
                app_path = find_app_bundle(main_js_path)
                if app_path:
                    remove_macos_immutable_flags(app_path)
                    remove_macos_quarantine(app_path)
                try:
                    _make_backup(main_js_path, content)
                except Exception as e2:
                    err(t(f"Backup error: {e2}", f"创建备份失败: {e2}"))
                    return False
            else:
                err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
                return False
        except Exception as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            return False

    hash_before = file_hash(main_js_path)

    info(t("Applying patches...", "正在写入补丁..."))
    print()

    applied = 0
    for r in results:
        if r.get("Applied"):
            applied += 1
        step(r["Name"], r.get("Applied", False), r.get("Detail", ""))
    print()

    if applied == 0:
        err(t("No patches applied.", "未应用任何补丁。"))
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
                    warn(t("Permission denied, retrying after removing flags...", "权限被拒绝，正在清除锁定标志后重试..."))
                    app_path = find_app_bundle(main_js_path)
                    if app_path:
                        remove_macos_immutable_flags(app_path)
                        remove_macos_quarantine(app_path)
                    time.sleep(0.5)
                    continue
                warn(t(f"Permission denied (file locked): {e}", f"权限被拒绝（文件被占用）: {e}"))
                if interactive and confirmed(t("Would you like to automatically close running Antigravity processes and retry?", "是否自动结束正在运行的 Antigravity 相关进程并重试？")):
                    terminate_processes(["Antigravity", "Antigravity IDE", "antigravity", "antigravity-ide"])
                    time.sleep(1.5)
                    continue
            err(t(f"Write error (Permission denied): {e}", f"写入失败（权限不足）: {e}"))
            if interactive:
                handle_patch_failure()
            return False
        except Exception as e:
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            if interactive:
                handle_patch_failure()
            return False

    if not write_success:
        if interactive:
            handle_patch_failure()
        return False

    # Clear compiled VS Code JS caches (CachedData / Code Cache)
    info(t("Clearing IDE compile caches...", "正在清理 IDE 字节码缓存..."))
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
        (t("Target", "目标文件"), os.path.basename(main_js_path)),
        (t("Patches", "已修补项"), t(f"{applied}/{len(results)} applied", f"已应用 {applied}/{len(results)} 项")),
    ]
    if os.path.exists(backup_path):
        panel_rows.append(
            (t("Backup", "备份文件"), f"{os.path.basename(backup_path)} ({format_bytes(file_size(backup_path))})")
        )
    if hash_before and hash_after:
        panel_rows.append((t("Before", "修补前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "修补后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    panel_rows.append((t("Done", "完成时间"), time.strftime('%H:%M:%S')))
    print_panel(t("PATCH COMPLETE", "补丁修补完成"), panel_rows)
    hint(t("Restart Antigravity IDE and sign in.", "请重启 Antigravity IDE 并登录生效。"))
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
        err(t(f"Backup file not found: {backup_path}", f"未找到备份文件: {backup_path}"))
        return False
    try:
        with open(backup_path, "r", encoding="utf-8", newline="") as f:
            data = f.read()
    except Exception as e:
        err(t(f"Could not read backup: {e}", f"无法读取备份文件: {e}"))
        return False

    backup_size = file_size(backup_path)
    if backup_size <= 2048:
        err(t("Backup looks too small — may be corrupted!", "备份文件体积过小 — 可能已损坏！"))
        if not interactive or not confirmed(t("Restore anyway?", "是否仍然强制还原？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return False

    if is_already_patched(data):
        warn(t("Backup itself appears to be patched!", "备份文件本身似乎已被打过补丁！"))
        if not interactive or not confirmed(t("Restore this patched backup?", "是否仍然还原这份含补丁的备份？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return False

    restore_question = (
        t("Restore this backup anyway?", "是否忽略警告继续还原此备份？")
        if backup_has_warnings
        else t("Restore backup?", "确认从备份还原原始文件？")
    )
    if not interactive:
        patched_backup, _ = apply_patches(data)
        if backup_has_warnings or current_content not in (data, patched_backup):
            err(t("Backup does not match the current IDE file. Automatic restore cancelled.", "备份文件与当前 IDE 版本不匹配，已中止自动还原。"))
            return False
    elif not confirmed(restore_question):
        hint(t("Restore cancelled.", "已取消还原操作。"))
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
            warn(t("Restore failed, retrying after removing flags...", "还原受阻，正在清除锁定标志后重试..."))
            app_path = find_app_bundle(main_js_path)
            if app_path:
                remove_macos_immutable_flags(app_path)
                remove_macos_quarantine(app_path)
            try:
                atomic_write_text(main_js_path, data, meta_source=backup_path, preserve_times=True)
                fix_posix_permissions(main_js_path)
            except Exception as e2:
                err(t(f"Restore error: {e2}", f"还原出错: {e2}"))
                return False
        else:
            err(t(f"Restore error: {e}", f"还原出错: {e}"))
            return False

    hash_after = file_hash(main_js_path)
    bundle_ok = restore_bundle(main_js_path)
    resign_macos_bundle(main_js_path)

    panel_rows = [(t("Target", "目标文件"), os.path.basename(main_js_path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append((t("Before", "还原前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "还原后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    panel_rows.append((t("Done", "完成时间"), time.strftime('%H:%M:%S')))
    print_panel(t("RESTORE COMPLETE", "备份还原完成"), panel_rows)
    return bundle_ok
