import sys
import os

from patcher.utils.admin import is_admin, run_as_admin
from patcher.utils.console import setup_console
from patcher.cli import run_cli, confirmed
from patcher.ide.commands import run_ide_command
from patcher.i18n import init_i18n, t


if __name__ == "__main__":
    setup_console()
    clean_argv = init_i18n(sys.argv[1:])
    try:
        direct_result = run_ide_command(clean_argv)
    except (OSError, ValueError) as e:
        print(f"  [!] {e}")
        sys.exit(1)
    if direct_result is not None:
        sys.exit(direct_result)

    if os.name == "nt" and os.environ.get("SKIP_ELEVATION") != "1" and not is_admin():
        if run_as_admin():
            sys.exit(0)
        else:
            print(t(
                "  [!] Could not elevate privileges. The script may fail to modify files.",
                "  [!] 无法提升管理员权限，可能无法修改受保护目录下的文件。",
            ))
    elif os.name == "posix" and not is_admin():
        print(t(
            "  [!] Root access is required to patch files in the root directory.",
            "  [!] 修补系统目录中的文件需要 root 权限。",
        ))
        if confirmed(t("Re-launch with sudo?", "是否使用 sudo 重新启动？")):
            try:
                if getattr(sys, "frozen", False):
                    args = ["sudo", sys.executable] + sys.argv[1:]
                else:
                    args = ["sudo", sys.executable] + sys.argv
                os.execvp("sudo", args)
            except Exception as e:
                print(t(f"  [!] Failed to re-launch with sudo: {e}", f"  [!] 使用 sudo 重启失败: {e}"))
                sys.exit(1)
        else:
            from patcher.constants import COLOR_YELLOW
            from patcher.utils.console import color
            print(color(t(
                "  [!] Proceeding without root. Write errors are possible.",
                "  [!] 将在非 root 权限下继续运行，写入时可能报错。",
            ), COLOR_YELLOW))
            print()

    try:
        run_cli(clean_argv)
    except KeyboardInterrupt:
        print(t("\n  [i] Exiting...", "\n  [i] 正在退出..."))
        sys.exit(0)
    except (PermissionError, OSError) as e:
        # Guard against unhandled filesystem tracebacks (e.g. macOS Errno 1 Operation not permitted
        # inside Antigravity.app) and show an actionable recovery hint instead.
        print(t(f"\n  [!] Filesystem error: {e}", f"\n  [!] 文件系统错误: {e}"))
        import sys as _sys

        if _sys.platform == "darwin":
            print(t("  [i] macOS blocked writing inside Antigravity.app.", "  [i] macOS 阻止了对 Antigravity.app 内部文件的写入。"))
            print(t("  [i] Close Antigravity APP and re-run with sudo:", "  [i] 请关闭 Antigravity APP 后使用 sudo 重新运行："))
            print("        sudo python main.py   (or sudo ./Open_AG_Patcher)")
            print(t("  [i] If it still says 'Operation not permitted', check flags:", "  [i] 若仍提示 'Operation not permitted'，请检查锁定标志："))
            print("        ls -lO /Applications/Antigravity.app/Contents/resources/bin/language_server")
        else:
            print(t(
                "  [i] No write access — re-run as admin/root and close Antigravity first.",
                "  [i] 无写入权限 — 请先关闭对应客户端并以管理员/root 身份重新运行。",
            ))
        sys.exit(1)
    except Exception as e:
        from patcher.constants import GITHUB_ISSUES_URL
        print(t(f"\n  [!] Unexpected error: {e}", f"\n  [!] 未预期的错误: {e}"))
        print(t(f"  [i] Please report it: {GITHUB_ISSUES_URL}", f"  [i] 请提交反馈: {GITHUB_ISSUES_URL}"))
        sys.exit(1)