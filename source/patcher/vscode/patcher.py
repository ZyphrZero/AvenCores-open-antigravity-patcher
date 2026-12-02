import os
import re
import shutil
import filecmp

from patcher.constants import COLOR_CYAN, COLOR_GREEN, COLOR_YELLOW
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
from patcher.utils.atomic import atomic_write_text
from patcher.utils.file import (
    file_hash,
    file_size,
    format_bytes,
    fix_posix_permissions,
)
from patcher.utils.update import handle_patch_failure

BAK_EXT = ".vscodebak"

# ---------------------------------------------------------------------------
# PART 1 — anchor string in legacy (< 1.12) unminified extension.js
PART1_ANCHOR = "outputChannel.appendLine('[INSTALL] Checking Antigravity releases...');"

# Flexible regex for PART 1: allows single/double quotes and whitespace while matching
# the complete appendLine(...) call (including closing parenthesis and optional ';')
# so the guard is injected right AFTER the statement.
PART1_ANCHOR_RE = re.compile(
    r"(outputChannel\s*\.\s*appendLine\s*\(\s*"
    r"(['\"])\[INSTALL\]\s*Checking Antigravity releases[^'\"]*\2"
    r"\s*\)\s*;?)"
)

# Guard injection for legacy extension.js: skip version check and re-download when an existing
# binary is already present at targetPathOverride or ~/.gemini/bin.
PART1_INJECT = (
    "{const __primary=options.targetPathOverride||getInstalledTargetPath();"
    "const __candidates=[__primary,"
    "(0,path_1.join)((0,path_1.dirname)(__primary),'antigravity'+((0,path_1.extname)(__primary)||''))];"
    "for(const __p of __candidates){if(__p&&await pathExists(__p)){"
    "outputChannel.appendLine('[INSTALL] Existing binary found at '+__p+'. "
    "Skipping version check and re-download.');return __p;}}}"
)

# PART 2 — force isChannelChanged = false so channel switches never overwrite the patched binary.
# Strict identifier match prevents false positives on unrelated `const X = a && b !== c;` lines.
PART2_RE = re.compile(
    r"const\s+isChannelChanged\s*=\s*"
    r"manifestFetched\s*&&\s*lastInstalledUrl\s*!==\s*releaseBaseUrl\s*;"
)
PART2_DONE_RE = re.compile(r"const\s+isChannelChanged\s*=\s*false\s*;")
PART2_REPLACEMENT = "const isChannelChanged = false;"

# 1.12/1.13+: minified loader also runs background update checks.
# Returning early before sidecar/manifest verification preserves the patched binary when .agybak exists.
MODERN_MARKER = "/* Open AG Patcher: keep patched backend */"
MODERN_TARGET_RE = re.compile(
    r"let\s+(?P<target>[A-Za-z_$][\w$]*)="
    r"(?P<override>[A-Za-z_$][\w$]*)!=null\?(?P=override):"
    r"[A-Za-z_$][\w$]*\(\),[A-Za-z_$][\w$]*="
    r"\(0,[A-Za-z_$][\w$]*\.dirname\)\((?P=target)\);"
)


def is_already_patched(content):
    """Return True if extension.js already has the legacy or modern (1.12+) patch applied."""
    return MODERN_MARKER in content or (
        (PART1_INJECT in content) and ("const isChannelChanged = false;" in content)
    )


def _apply_part1(content):
    """Return (new_content, status) where status is 'applied', 'already', or 'not-found'."""
    if MODERN_MARKER in content or PART1_INJECT in content:
        return content, "already"
    modern = list(MODERN_TARGET_RE.finditer(content))
    if (
        len(modern) == 1
        and "targetPathOverride:" in content
        and "[INSTALL] Initializing update check." in content
    ):
        match = modern[0]
        target = match.group("target")
        guard = (
            MODERN_MARKER
            + f'if(require("fs").existsSync({target})&&'
            + f'require("fs").existsSync({target}+".agybak"))return {target};'
        )
        return content[:match.end()] + guard + content[match.end():], "applied"
    m = PART1_ANCHOR_RE.search(content)
    if m:
        insert_at = m.end(1)
        new_content = content[:insert_at] + PART1_INJECT + content[insert_at:]
        return new_content, "applied"
    # Exact-string fallback for unusual formatting
    idx = content.find(PART1_ANCHOR)
    if idx == -1:
        return content, "not-found"
    insert_at = idx + len(PART1_ANCHOR)
    new_content = content[:insert_at] + PART1_INJECT + content[insert_at:]
    return new_content, "applied"


def _apply_part2(content):
    """Return (new_content, status) for the channel-change check."""
    if MODERN_MARKER in content:
        # The modern early-return guard bypasses the entire installer including channel checks.
        return content, "already"
    if PART2_DONE_RE.search(content):
        # Already patched; still replace any remaining unpatched occurrence if duplicated.
        new_content, n = PART2_RE.subn(PART2_REPLACEMENT, content)
        if n:
            return new_content, "applied"
        return content, "already"
    new_content, n = PART2_RE.subn(PART2_REPLACEMENT, content)
    if not n:
        return content, "not-found"
    return new_content, "applied"


def _make_backup(path):
    bak = path + BAK_EXT
    if os.path.exists(bak):
        if filecmp.cmp(path, bak, shallow=False):
            return
        info(t(
            f"Backup is stale (extension updated) — refreshing {os.path.basename(path)}{BAK_EXT}",
            f"检测到扩展已更新，正在刷新备份 -> {os.path.basename(path)}{BAK_EXT}",
        ))
    else:
        info(t(f"Creating backup -> {os.path.basename(path)}{BAK_EXT}", f"正在创建备份 -> {os.path.basename(path)}{BAK_EXT}"))
    shutil.copy2(path, bak)
    fix_posix_permissions(bak)
    ok(t(f"Backup: {os.path.basename(bak)} ({format_bytes(file_size(bak))})", f"已创建备份: {os.path.basename(bak)} ({format_bytes(file_size(bak))})"))


def do_patch_vscode(extension_js_path):
    """Patch extension.js of the google.google-antigravity extension."""
    from patcher.cli import confirmed

    if not extension_js_path or not os.path.isfile(extension_js_path):
        err(t("Antigravity VS Code extension.js not found.", "未找到 Antigravity VS Code 扩展的 extension.js。"))
        hint(t("Install the 'Google Antigravity' extension in VS Code and run it once.", "请先在 VS Code 中安装 'Google Antigravity' 扩展并启动运行一次。"))
        return False

    path = extension_js_path
    info(t(f"Target: {color(path, COLOR_CYAN)}", f"目标路径: {color(path, COLOR_CYAN)}"))
    hint(t(f"Size: {color(format_bytes(file_size(path)), COLOR_CYAN)}", f"文件大小: {color(format_bytes(file_size(path)), COLOR_CYAN)}"))
    print()

    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            content = f.read()
    except Exception as e:
        err(t(f"Read error: {e}", f"读取文件失败: {e}"))
        handle_patch_failure()
        return False

    already = is_already_patched(content)

    new_content, s1 = _apply_part1(content)
    new_content, s2 = _apply_part2(new_content)

    statuses = [s1, s2]
    if all(s == "not-found" for s in statuses):
        err(t("Patch patterns not found in extension.js (unsupported extension version?).", "未在 extension.js 中找到补丁特征模式（扩展版本暂不支持？）。"))
        handle_patch_failure()
        return False

    if all(s in ("already", "not-found") for s in statuses) and already:
        hint(t("extension.js already patched (both parts).", "extension.js 已打补丁（全部守卫已生效）。"))
        if not confirmed(t("Apply patch anyway?", "是否仍然重新应用补丁？")):
            return True
        # Re-patch: rebuild from pristine backup when available
        bak = path + BAK_EXT
        if os.path.isfile(bak):
            try:
                with open(bak, "r", encoding="utf-8", newline="") as f:
                    new_content = f.read()
            except Exception as e:
                warn(t(f"Could not read backup for re-patch: {e}", f"重打补丁时读取备份失败: {e}"))
        new_content, s1 = _apply_part1(new_content)
        new_content, s2 = _apply_part2(new_content)

    changed = new_content != content
    if changed:
        try:
            if not already:
                _make_backup(path)
        except (PermissionError, OSError) as e:
            err(t(f"Backup error: {e}", f"创建备份失败: {e}"))
            hint(t("Close VS Code windows and retry. If installed as root, re-run with sudo.", "请关闭所有 VS Code 窗口后重试；若安装在系统目录请使用 sudo。"))
            handle_patch_failure()
            return False
        try:
            atomic_write_text(path, new_content)
            fix_posix_permissions(path)
        except PermissionError as e:
            err(t(f"Write error (file locked?): {e}", f"写入失败（文件被占用？）: {e}"))
            hint(t("Close VS Code windows and retry.", "请关闭所有 VS Code 窗口后重试。"))
            handle_patch_failure()
            return False
        except Exception as e:
            err(t(f"Write error: {e}", f"写入失败: {e}"))
            handle_patch_failure()
            return False

    applied_parts = sum(1 for s in statuses if s in ("applied", "already"))
    print()
    step(
        t("Patch Antigravity VS Code extension", "修补 Antigravity VS Code 扩展"),
        bool(changed or already),
        t(f"{applied_parts}/2 part(s)", f"已应用 {applied_parts}/2 项"),
    )
    print()
    panel_rows = [
        (t("Target", "扩展目录"), os.path.basename(os.path.dirname(path))),
        (t("File", "目标文件"), os.path.basename(path)),
        ("Part 1", {"applied": t("injected skip-download guard", "已注入防覆写下载守卫"),
                    "already": t("already patched", "已打补丁"),
                    "not-found": t("pattern not found", "未找到特征模式")}[s1]),
        ("Part 2", {"applied": "isChannelChanged -> false",
                    "already": t("already patched", "已打补丁"),
                    "not-found": t("pattern not found", "未找到特征模式")}[s2]),
    ]
    hash_before = file_hash(path)
    panel_rows.append((t("Hash", "当前哈希"), f"{hash_before[:8]}...{hash_before[56:]}" if hash_before else "n/a"))
    print_panel(t("PATCH COMPLETE", "补丁修补完成") if (changed or already) else t("PATCH SKIPPED", "已跳过修补"), panel_rows)
    if changed:
        hint(t("Reload VS Code window (Developer: Reload Window) for the change to take effect.", "请在 VS Code 中执行 Developer: Reload Window 重新加载窗口以生效。"))
    return True


def do_restore_vscode(extension_js_path):
    """Restore extension.js from .vscodebak and also restore ~/.gemini/bin
    (antigravity/agy) from .agybak if present."""
    from patcher.cli import confirmed

    if not extension_js_path or not os.path.isfile(extension_js_path):
        err(t("Antigravity VS Code extension.js not found.", "未找到 Antigravity VS Code 扩展的 extension.js。"))
        return

    path = extension_js_path
    bak = path + BAK_EXT
    if not os.path.exists(bak):
        warn(t(f"No backup for {os.path.basename(path)} (nothing to restore).", f"未找到 {os.path.basename(path)} 的备份文件（无需还原）。"))
        return

    try:
        with open(path, "r", encoding="utf-8", newline="") as f:
            content = f.read()
    except Exception as e:
        err(t(f"Read error: {e}", f"读取文件失败: {e}"))
        return

    if not is_already_patched(content):
        warn(t("extension.js is not patched — skipping restore (backup may be a different build).", "extension.js 当前未打补丁 — 默认跳过还原（备份可能属于其他版本）。"))
        if not confirmed(t("Restore from backup anyway?", "是否仍然强制从备份还原？")):
            hint(t("Restore cancelled.", "已取消还原操作。"))
            return

    if not confirmed(t("Restore Antigravity VS Code extension.js from backup?", "确认从备份还原 Antigravity VS Code 扩展脚本？")):
        hint(t("Restore cancelled.", "已取消还原操作。"))
        return

    hash_before = file_hash(path)
    try:
        with open(bak, "r", encoding="utf-8", newline="") as f:
            bak_text = f.read()
        atomic_write_text(path, bak_text, meta_source=bak, preserve_times=True)
        fix_posix_permissions(path)
    except PermissionError as e:
        err(t(f"Restore error (file locked?): {e}", f"还原出错（文件被占用？）: {e}"))
        hint(t("Close VS Code windows and retry.", "请关闭所有 VS Code 窗口后重试。"))
        return
    except Exception as e:
        err(t(f"Restore error: {e}", f"还原出错: {e}"))
        return

    hash_after = file_hash(path)
    print()
    panel_rows = [(t("Target", "目标文件"), os.path.basename(path))]
    if hash_before and hash_after and hash_before != hash_after:
        panel_rows.append((t("Before", "还原前哈希"), f"{hash_before[:8]}...{hash_before[56:]}"))
        panel_rows.append((t("After", "还原后哈希"), f"{hash_after[:8]}...{hash_after[56:]}"))
    print_panel(t("RESTORE COMPLETE", "备份还原完成"), panel_rows)
    hint(t("Reload VS Code window (Developer: Reload Window) for the change to take effect.", "请在 VS Code 中执行 Developer: Reload Window 重新加载窗口以生效。"))

    # --- Restore ~/.gemini/bin binary if backed up ---
    from patcher.vscode.discovery import find_gemini_antigravity_binary
    from patcher.agy.patcher import do_restore_agy

    gemini_bin = find_gemini_antigravity_binary()
    if gemini_bin and os.path.exists(gemini_bin + ".agybak"):
        print()
        info(t(f"Found patched binary backup: {color(gemini_bin, COLOR_CYAN)}", f"发现扩展后端二进制备份: {color(gemini_bin, COLOR_CYAN)}"))
        do_restore_agy(gemini_bin)
    elif gemini_bin:
        hint(t(f"Binary {os.path.basename(gemini_bin)} in ~/.gemini/bin has no backup — nothing to restore.", f"~/.gemini/bin 中的 {os.path.basename(gemini_bin)} 无备份文件 — 无需还原。"))
