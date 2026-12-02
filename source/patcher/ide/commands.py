"""Direct non-interactive IDE commands (--check-ide / --patch-ide / --restore-ide)."""

import argparse
import os

from patcher.i18n import t
from patcher.ide.backend import bundle_status
from patcher.ide.discovery import (
    find_install_root,
    find_main_js,
    get_ag_version,
    resolve_target_path,
)
from patcher.ide.patcher import IDE_RE, do_patch, do_restore, is_already_patched
from patcher.utils.console import err, info


def run_ide_command(argv):
    """Return exit code for direct IDE CLI flags, or None to enter the interactive menu."""
    flags = ("--check-ide", "--patch-ide", "--restore-ide")
    if not any(arg in flags or arg.split("=", 1)[0] in flags for arg in argv):
        return None
    parser = argparse.ArgumentParser(description=t("Check, patch or restore Antigravity IDE", "检查、修补或还原 Antigravity IDE"))
    group = parser.add_mutually_exclusive_group(required=True)
    for flag in flags:
        group.add_argument(
            flag,
            nargs="?",
            const="",
            metavar="PATH",
            help=t("auto-detect IDE, or use the given folder/main.js", "自动检测 IDE，或指定安装目录/main.js 路径"),
        )
    args = parser.parse_args(argv)
    action = next(flag for flag in flags if getattr(args, flag[2:].replace("-", "_")) is not None)
    raw = getattr(args, action[2:].replace("-", "_"))
    path = resolve_target_path(raw) if raw else find_main_js(find_install_root())
    if not path or not os.path.isfile(path) or os.path.basename(path).lower() != "main.js":
        err(t("Antigravity IDE main.js not found. Pass the IDE installation folder explicitly.", "未找到 Antigravity IDE 的 main.js，请显式指定 IDE 安装目录路径。"))
        return 2

    info(t(f"Target: {path}", f"目标路径: {path}"))
    info(t(
        f"Antigravity IDE version: {get_ag_version(path)[0] or 'unknown'}",
        f"Antigravity IDE 版本: {get_ag_version(path)[0] or '未知'}",
    ))
    if action == "--check-ide":
        with open(path, encoding="utf-8", newline="") as stream:
            content = stream.read()
        status = (
            "patched"
            if is_already_patched(content)
            else "unpatched"
            if IDE_RE.search(content)
            else "unsupported"
        )
        info(t(f"Status: {status}", f"补丁状态: {status}"))
        bundled = bundle_status(path)
        for component, state in bundled.items():
            info(f"{component}: {state}")
        if any(state in ("unsupported", "missing") for state in bundled.values()):
            return 2
        if any(state != "patched" for state in bundled.values()):
            return 1
        return {"patched": 0, "unpatched": 1, "unsupported": 2}[status]

    if action == "--patch-ide":
        return 0 if do_patch(path, interactive=False) else 1
    return 0 if do_restore(path, interactive=False) else 1
