import os
import sys
import webbrowser
import locale

from patcher.constants import (
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_YELLOW,
    COLOR_RED,
    COLOR_MAGENTA,
    COLOR_BOLD,
    COLOR_DIM,
    COLOR_WHITE,
    COLOR_UNDERLINE,
    DOWNLOAD_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    VERSION,
)
from patcher.i18n import is_zh, set_lang, t, toggle_lang
from patcher.utils.console import (
    _visible_len,
    color,
    link,
    clear_screen,
    print_banner,
    print_menu_section,
    print_menu_row,
    print_menu_divider,
    print_menu_footer,
    info,
    hint,
    ok,
    warn,
    err,
    cancel,
)

from patcher.utils.file import file_size, format_bytes
from patcher.utils.update import (
    check_for_updates,
    start_background_update_check,
    print_update_status_notice,
)

from patcher.ide.discovery import (
    find_install_root,
    find_main_js,
    get_ag_version,
    resolve_target_path,
)
from patcher.ide.patcher import is_already_patched, do_patch, do_restore
from patcher.agy.discovery import find_agy_binary, resolve_agy_path
from patcher.agy.patcher import (
    get_status as get_agy_status,
    get_status_from_bytes as get_agy_status_from_bytes,
    get_detailed_status as get_agy_detailed_status,
    get_orchestrator_status as get_agy_orch_status,
    get_orchestrator_status_from_bytes as get_agy_orch_status_from_bytes,
    do_patch_agy,
    do_patch_agy_orchestrator,
    do_restore_agy,
)

from patcher.manager.discovery import find_manager_binary, resolve_manager_path, get_antigravity_version
from patcher.manager.patcher import (
    get_detailed_status as get_mgr_detailed_status,
    get_manager_orchestrator_status as get_mgr_orch_status,
    do_patch_manager,
    do_patch_manager_orchestrator,
    do_restore_manager,
)

from patcher.vscode.discovery import (
    find_extension_js,
    resolve_extension_path,
    find_gemini_antigravity_binary,
    describe_gemini_binary_path,
)
from patcher.vscode.patcher import (
    is_already_patched as is_vscode_patched,
    do_patch_vscode,
    do_restore_vscode,
)


def pause(prompt=None):
    if prompt is None:
        prompt = t("  Press Enter to return to menu...", "  按 Enter 键返回主菜单...")
    print(color(prompt, COLOR_DIM), end="", flush=True)
    if not getattr(sys.stdin, "isatty", lambda: False)():
        _read_console_line("")
        print()
        return
    if os.name == "nt":
        import msvcrt
        try:
            while msvcrt.kbhit():
                msvcrt.getch()
            while True:
                ch = msvcrt.getch()
                if ch in (b"\r", b"\n"):
                    break
        except Exception:
            input()
    else:
        try:
            import tty
            import termios
            fd = sys.stdin.fileno()
            old_settings = termios.tcgetattr(fd)
            try:
                tty.setraw(fd)
                while True:
                    ch = sys.stdin.read(1)
                    if ch in ("\r", "\n"):
                        break
            finally:
                termios.tcsetattr(fd, termios.TCSADRAIN, old_settings)
        except Exception:
            input()
    print()



def print_launch_examples():
    script_name = os.path.basename(sys.argv[0]) or "main.py"
    cmd = script_name if getattr(sys, "frozen", False) else f"python {script_name}"
    windows_example = f'{cmd} "C:\\Path\\To\\Antigravity IDE"'
    macos_example = f'{cmd} "/Applications/Antigravity IDE.app"'
    linux_example = f'{cmd} "/usr/share/antigravity-ide"'

    hint(t("Usage examples with custom path:", "指定自定义路径的启动示例："))
    print(f"      Windows: {color(windows_example, COLOR_YELLOW)}")
    print(f"      macOS:   {color(macos_example, COLOR_YELLOW)}")
    print(f"      Linux:   {color(linux_example, COLOR_YELLOW)}")


def print_path_examples():
    windows_path = r"C:\Users\Name\AppData\Local\Programs\Antigravity IDE"
    macos_path = "/Applications/Antigravity IDE.app"
    linux_path = "/usr/share/antigravity-ide"

    hint(t("Path examples:", "路径示例："))
    print(f"      Windows: {color(windows_path, COLOR_YELLOW)}")
    print(f"      macOS:   {color(macos_path, COLOR_YELLOW)}")
    print(f"      Linux:   {color(linux_path, COLOR_YELLOW)}")


def _read_console_line(prompt):
    print(prompt, end="", flush=True)

    stdin_buffer = getattr(sys.stdin, "buffer", None)
    if stdin_buffer is None:
        return sys.stdin.readline().rstrip("\r\n")

    raw = stdin_buffer.readline()
    if not raw:
        return ""

    encodings = [
        sys.stdin.encoding,
        locale.getpreferredencoding(False),
        "utf-8",
        "latin-1",
    ]
    for encoding in [e for e in encodings if e]:
        try:
            return raw.decode(encoding).rstrip("\r\n")
        except UnicodeDecodeError:
            pass

    return raw.decode("utf-8", errors="replace").rstrip("\r\n")


def prompt_yn(question):
    question = question.rstrip()
    prompt = f"  [?] {question} ({color('y', COLOR_GREEN)}/{color('n', COLOR_RED)}): "
    return _read_console_line(prompt).strip().lower()


def confirmed(question):
    """Return True when the user answers yes."""
    return prompt_yn(question) in ("y", "yes", "是")


def offer_download_and_block(software_name="Antigravity APP", target_type=None):
    err(t(
        f"{software_name} path is not set or software is not installed.",
        f"未设置 {software_name} 路径，或尚未安装该软件。",
    ))
    err(t("Patching attempt blocked.", "已中止本次补丁操作。"))
    hint(t(f"Download URL: {color(DOWNLOAD_URL, COLOR_CYAN)}", f"官方下载页面: {color(DOWNLOAD_URL, COLOR_CYAN)}"))
    print()
    print_menu_row("1", t("Open download page in browser", "在浏览器中打开下载页面"), DOWNLOAD_URL, COLOR_GREEN)
    print_menu_row(
        "2",
        t(f"Specify path to installed {software_name}", f"手动指定已安装的 {software_name} 路径"),
        t("manual path selection", "手动输入目录或文件路径"),
        COLOR_CYAN,
    )
    print_menu_row("0", t("Return to main menu", "返回主菜单"), "", COLOR_RED)
    print()

    action = _read_console_line(color(t("  Select option > ", "  请选择操作编号 > "), COLOR_CYAN, COLOR_BOLD)).strip()
    if action == "1":
        webbrowser.open(DOWNLOAD_URL)
        ok(t(f"Opening: {color(DOWNLOAD_URL, COLOR_CYAN)}", f"正在打开: {color(DOWNLOAD_URL, COLOR_CYAN)}"))
        return None
    elif action == "2":
        print()
        hint(t(f"Enter the path to {software_name}.", f"请输入 {software_name} 的路径。"))
        print_path_examples()
        raw = _read_console_line(color(t(f"\n  {software_name} Path > ", f"\n  {software_name} 路径 > "), COLOR_CYAN, COLOR_BOLD)).strip()
        if raw:
            if target_type == "ide" or software_name == "Antigravity IDE":
                new_path = resolve_target_path(raw)
                if new_path and os.path.isdir(new_path):
                    new_path = find_main_js(new_path)
                if new_path and os.path.isfile(new_path) and new_path.endswith("main.js"):
                    ok(t(f"{software_name} path updated!", f"{software_name} 路径已更新！"))
                    return new_path
                else:
                    err(t(
                        f"Could not resolve a valid {software_name} target (main.js not found).",
                        f"无法解析有效的 {software_name} 目标（未找到 main.js）。",
                    ))
            elif target_type == "manager" or software_name in ("Antigravity APP", "Antigravity 2.0"):
                new_path = resolve_manager_path(raw)
                if new_path and os.path.isfile(new_path):
                    ok(t(f"{software_name} path updated!", f"{software_name} 路径已更新！"))
                    return new_path
                else:
                    err(t(
                        f"Could not resolve a valid {software_name} target (language_server not found).",
                        f"无法解析有效的 {software_name} 目标（未找到 language_server）。",
                    ))
            elif target_type == "agy" or software_name == "Antigravity CLI":
                new_path = resolve_agy_path(raw)
                if new_path and os.path.isfile(new_path):
                    ok(t(f"{software_name} path updated!", f"{software_name} 路径已更新！"))
                    return new_path
                else:
                    err(t(f"Could not resolve a valid {software_name} target.", f"无法解析有效的 {software_name} 目标。"))
            else:
                p = resolve_target_path(raw) or resolve_manager_path(raw) or resolve_agy_path(raw)
                if p and os.path.exists(p):
                    ok(t("Path updated!", "路径已更新！"))
                    return p
                else:
                    err(t("Invalid path provided.", "提供的路径无效。"))
        return None
    else:
        cancel(t("Cancelled.", "已取消。"))
        return None


def _kv(label, value_text, value_color):
    """Print an aligned key/value status line (handles CJK wide labels)."""
    col_width = 12 if is_zh() else 9
    pad = max(1, col_width - _visible_len(label))
    print(f"      {label}{' ' * pad}{color(value_text, value_color)}")


def _format_orch_status_label(state):
    if state == "patched":
        return t("unlocked", "已解限"), COLOR_GREEN
    if state == "partial":
        return t(
            "partially unlocked (run ORCHESTRATOR -> 5)",
            "部分已解限（请执行 编排器解限 -> 5）",
        ), COLOR_YELLOW
    if state == "unpatched":
        return t("locked (default)", "未解限（官方默认）"), COLOR_YELLOW
    if state == "not_applicable":
        return t("not applicable (older build)", "不适用（旧版本）"), COLOR_DIM
    return t("unsupported build", "不支持的构建版本"), COLOR_RED


def _format_agy_patch_from_state(st):
    if st == "patched":
        return t("already patched", "已打补丁"), COLOR_GREEN
    if st == "partial":
        return t("partially patched (run PATCH -> 3 to complete)", "部分已修补（请执行 补丁 -> 3 补齐）"), COLOR_YELLOW
    if st == "unpatched":
        return t("not patched", "未打补丁"), COLOR_YELLOW
    return t("unsupported build (signature not found)", "不支持的构建版本（未找到特征签名）"), COLOR_RED


def _format_agy_patch_label(path):
    st, _ = get_agy_status(path)
    return _format_agy_patch_from_state(st)


def _format_agy_info(path):
    detail = get_agy_detailed_status(path)
    return (
        _format_agy_patch_from_state(detail["status"]),
        _format_orch_status_label(detail["orch_state"]),
    )


def _format_vscode_backend_info(path):
    try:
        from patcher.ide.backend import transform_backend
        with open(path, "rb") as f:
            data = f.read()
    except OSError:
        err_lbl = (t("unreadable", "无法读取"), COLOR_RED)
        return err_lbl, err_lbl

    orch_lbl = _format_orch_status_label(get_agy_orch_status_from_bytes(data))
    try:
        _, state, _ = transform_backend(data)
        if state == "patched":
            patch_lbl = (t("already patched (auth + CLI)", "已打补丁（认证 + CLI 门控）"), COLOR_GREEN)
        elif state == "partial":
            patch_lbl = (t("partially patched (run PATCH -> 4 to complete)", "部分已修补（请执行 补丁 -> 4 补齐）"), COLOR_YELLOW)
        else:
            patch_lbl = (t("not patched", "未打补丁"), COLOR_YELLOW)
    except LookupError:
        patch_lbl = _format_agy_patch_from_state(get_agy_status_from_bytes(data))
    except ValueError:
        patch_lbl = (t("unsupported build (signature not found)", "不支持的构建版本（未找到特征签名）"), COLOR_RED)
    return patch_lbl, orch_lbl


def _format_vscode_backend_label(path):
    return _format_vscode_backend_info(path)[0]


def _format_mgr_patch_from_detail(detail):
    st = detail["status"]
    cstate = detail["client_state"]
    if st == "patched":
        if cstate == "patched":
            return t("already patched (auth + client gate)", "已打补丁（认证 + 客户端双门控）"), COLOR_GREEN
        return t("already patched", "已打补丁"), COLOR_GREEN
    if st == "partial":
        if detail["auth_state"] == "patched" and cstate != "patched":
            return t(
                "partially patched (missing client gate — run PATCH -> 2)",
                "部分已修补（缺少客户端门控 — 请执行 补丁 -> 2）",
            ), COLOR_YELLOW
        return t("partially patched (run PATCH -> 2 to complete)", "部分已修补（请执行 补丁 -> 2 补齐）"), COLOR_YELLOW
    if st == "unpatched":
        if detail["backup_stale"]:
            return t("not patched (app updated — re-apply patch)", "未打补丁（应用已更新 — 请重新应用补丁）"), COLOR_YELLOW
        return t("not patched", "未打补丁"), COLOR_YELLOW
    return t("unsupported build (signature not found)", "不支持的构建版本（未找到特征签名）"), COLOR_RED


def _format_mgr_patch_label(path):
    return _format_mgr_patch_from_detail(get_mgr_detailed_status(path))


def _format_mgr_info(path):
    detail = get_mgr_detailed_status(path)
    return (
        _format_mgr_patch_from_detail(detail),
        _format_orch_status_label(detail.get("orch_state", "unknown")),
    )


def _format_component_state(state):
    mapping = {
        "patched": t("patched", "已打补丁"),
        "unpatched": t("unpatched", "未打补丁"),
        "partial": t("partial", "部分已修补"),
        "missing": t("missing", "缺失"),
        "unsupported": t("unsupported", "不支持"),
    }
    return mapping.get(state, state)


def print_target_info(main_js_path, manager_path="", agy_path="", vscode_path="", vscode_agy_path="", show_search_line=False):
    if show_search_line:
        info(t("Searching for installations...", "正在自动搜索本地客户端安装路径..."))

    lbl_target = t("Target:", "目标:")
    lbl_status = t("Status:", "状态:")
    lbl_patch = t("Patch:", "补丁:")
    lbl_orch = t("Orch:", "编排器:")
    lbl_version = t("Version:", "版本:")
    lbl_size = t("Size:", "大小:")
    txt_not_found_cap = t("Not found", "未找到")
    txt_found = t("found", "已定位")
    txt_not_found = t("not found", "未找到")
    txt_unreadable = t("unreadable", "无法读取")

    # 1. Antigravity IDE Info
    print_menu_section("ANTIGRAVITY IDE")
    _kv(lbl_target, main_js_path if main_js_path else txt_not_found_cap, COLOR_CYAN)
    if main_js_path and os.path.exists(main_js_path):
        try:
            with open(main_js_path, "r", encoding="utf-8", newline="") as f:
                content = f.read()
            _kv(lbl_status, txt_found, COLOR_GREEN)
            patched = is_already_patched(content)
            from patcher.ide.backend import bundle_status
            bundled = bundle_status(main_js_path)
            patched = patched and all(state == "patched" for state in bundled.values())
            _kv(lbl_patch, t("already patched", "已打补丁") if patched else t("not patched", "未打补丁"),
                COLOR_GREEN if patched else COLOR_YELLOW)
            comp_labels = {
                "bundled installer": t("bundled installer:", "内置加载器:"),
                "agy backend": t("agy backend:", "AGY 后端:"),
            }
            for component, state in bundled.items():
                c_col = COLOR_GREEN if state == "patched" else (COLOR_RED if state in ("unsupported", "missing") else COLOR_YELLOW)
                _kv(comp_labels.get(component, component + ":"), _format_component_state(state), c_col)
        except Exception:
            _kv(lbl_status, txt_unreadable, COLOR_RED)
            _kv(lbl_patch, txt_unreadable, COLOR_RED)

        ver_str, _ = get_ag_version(main_js_path)
        _kv(lbl_version, ver_str if ver_str else t("not detected", "未检测到"),
            COLOR_GREEN if ver_str else COLOR_YELLOW)

        size = file_size(main_js_path)
        _kv(lbl_size, format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv(lbl_status, txt_not_found, COLOR_YELLOW)

    print()

    # 2. Antigravity APP Info
    print_menu_section("ANTIGRAVITY APP")
    _kv(lbl_target, manager_path if manager_path else txt_not_found_cap, COLOR_CYAN)
    if manager_path and os.path.isfile(manager_path):
        _kv(lbl_status, txt_found, COLOR_GREEN)
        (mgr_label, mgr_color), (mgr_orch_label, mgr_orch_color) = _format_mgr_info(manager_path)
        _kv(lbl_patch, mgr_label, mgr_color)
        _kv(lbl_orch, mgr_orch_label, mgr_orch_color)

        ver_str = get_antigravity_version(manager_path)
        _kv(lbl_version, ver_str if ver_str else t("not detected", "未检测到"),
            COLOR_GREEN if ver_str else COLOR_YELLOW)

        size = file_size(manager_path)
        _kv(lbl_size, format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv(lbl_status, txt_not_found, COLOR_YELLOW)

    print()

    # 3. Antigravity CLI Info
    print_menu_section("ANTIGRAVITY CLI")
    _kv(lbl_target, agy_path if agy_path else txt_not_found_cap, COLOR_CYAN)
    if agy_path and os.path.isfile(agy_path):
        _kv(lbl_status, txt_found, COLOR_GREEN)
        (agy_label, agy_color), (agy_orch_label, agy_orch_color) = _format_agy_info(agy_path)
        _kv(lbl_patch, agy_label, agy_color)
        _kv(lbl_orch, agy_orch_label, agy_orch_color)
        size = file_size(agy_path)
        _kv(lbl_size, format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv(lbl_status, txt_not_found, COLOR_YELLOW)

    print()

    # 4. Antigravity VS Code Extension Info (extension.js + agy binary)
    print_menu_section(t("ANTIGRAVITY VS CODE EXTENSION", "ANTIGRAVITY VS CODE 扩展"))
    _kv(lbl_target, vscode_path if vscode_path else txt_not_found_cap, COLOR_CYAN)
    if vscode_path and os.path.isfile(vscode_path):
        _kv(lbl_status, txt_found, COLOR_GREEN)
        try:
            with open(vscode_path, "r", encoding="utf-8") as f:
                content = f.read()
            patched = is_vscode_patched(content)
            _kv(lbl_patch, t("already patched", "已打补丁") if patched else t("not patched", "未打补丁"),
                COLOR_GREEN if patched else COLOR_YELLOW)
        except Exception:
            _kv(lbl_patch, txt_unreadable, COLOR_RED)
        size = file_size(vscode_path)
        _kv(lbl_size, format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv(lbl_status, txt_not_found, COLOR_YELLOW)

    print()

    _kv(t("AGY Bin:", "AGY 后端:"), vscode_agy_path if vscode_agy_path else txt_not_found_cap, COLOR_CYAN)
    if vscode_agy_path and os.path.isfile(vscode_agy_path):
        _kv(lbl_status, txt_found, COLOR_GREEN)
        (vbin_label, vbin_color), (vbin_orch_label, vbin_orch_color) = _format_vscode_backend_info(vscode_agy_path)
        _kv(lbl_patch, vbin_label, vbin_color)
        _kv(lbl_orch, vbin_orch_label, vbin_orch_color)
        size = file_size(vscode_agy_path)
        _kv(lbl_size, format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv(lbl_status, txt_not_found, COLOR_YELLOW)


def show_about():
    clear_screen()
    print_banner()
    print_menu_section(t("ABOUT OPEN AG PATCHER", "关于 OPEN AG PATCHER"))
    print()
    print(f"  {color('Open AG Patcher', COLOR_BOLD, COLOR_CYAN)} v{VERSION}")
    print(t(
        "  Open-source client-side gate patcher for Antigravity products:",
        "  面向 Antigravity 全端产品的开源本地客户端门控补丁工具：",
    ))
    print(t(
        "  Antigravity IDE, Antigravity APP (language_server), Antigravity CLI (agy),",
        "  Antigravity IDE、Antigravity APP (language_server)、Antigravity CLI (agy)",
    ))
    print(t(
        "  and the Google Antigravity VS Code extension.",
        "  以及 Google Antigravity VS Code 扩展。",
    ))
    print()
    hint(t("Features:", "核心特性："))
    print(f"   • {color('Antigravity IDE patch', COLOR_GREEN)} — {t('main.js isGoogleInternal bypass & 2.9+ backend', 'main.js isGoogleInternal 与 2.9+ 捆绑后端修补')}")
    print(f"   • {color('Antigravity APP patch', COLOR_GREEN)} — {t('language_server auth & client eligibility gates', 'language_server 认证与客户端资格双门控修补')}")
    print(f"   • {color('Antigravity CLI patch', COLOR_GREEN)} — {t('agy multi-gate eligibility & embedded server auth', 'agy 多架构双链路资格门控与内嵌服务认证修补')}")
    print(f"   • {color('Orchestrator unlock', COLOR_MAGENTA)}   — {t('standalone role candidate unlock (APP / CLI / backend)', '独立解开 APP / CLI / 捆绑后端 Orchestrator 角色候选限制')}")
    print(f"   • {color('Backup & Restore', COLOR_GREEN)}      — {t('atomic, verifiable, reversible modifications', '原子替换、备份校验与无损一键还原')}")
    print()
    repo_link = link(GITHUB_REPO_URL, GITHUB_REPO, COLOR_CYAN, COLOR_UNDERLINE)
    attr_link = link("https://github.com/QNIX-Dev/eligibility-antigravity-patcher", "eligibility-antigravity-patcher", COLOR_CYAN, COLOR_UNDERLINE)
    orch_link = link("https://github.com/Fanch-hui/agy-lab", "agy-lab", COLOR_CYAN, COLOR_UNDERLINE)
    hint(t("Repository & License:", "代码仓库与开源协议："))
    print(f"   • GitHub:  {repo_link}")
    print(f"   • {t('License', '许可证')}: GPL-3.0 (Upstream: AvenCores / trustybird; Attribution: {attr_link}, {orch_link} / MIT)")



def redraw_main_screen(main_js_path, manager_path="", agy_path="", vscode_path="", vscode_agy_path="", show_search_line=False):

    clear_screen()
    print_banner()
    print_target_info(main_js_path, manager_path, agy_path, vscode_path=vscode_path,
                      vscode_agy_path=vscode_agy_path, show_search_line=show_search_line)
    print()
    print_update_status_notice()


def set_vscode_path(new_path):
    """Callback for do_patch_vscode_flow to update vscode_path in run_cli."""
    frame = sys._getframe(2)
    if frame.f_code.co_name == "run_cli":
        frame.f_locals["vscode_path"] = new_path


def set_vscode_agy_path(new_path):
    """Callback for do_patch_vscode_flow to update vscode_agy_path in run_cli."""
    frame = sys._getframe(2)
    if frame.f_code.co_name == "run_cli":
        frame.f_locals["vscode_agy_path"] = new_path


def _same_file_path(path_a, path_b):
    if not path_a or not path_b:
        return False
    try:
        if os.path.exists(path_a) and os.path.exists(path_b):
            return os.path.samefile(path_a, path_b)
    except OSError:
        pass
    return os.path.normcase(os.path.abspath(path_a)) == os.path.normcase(os.path.abspath(path_b))


def _print_orchestrator_targets(manager_path, agy_path, vscode_agy_path):
    lbl_orch = t("Orch:", "编排器:")
    txt_not_found = t("Not found", "未找到")

    print_menu_section(t("ORCHESTRATOR TARGETS", "ORCHESTRATOR 解限目标"))
    # 1. Antigravity APP
    _kv(t("APP:", "APP:"), manager_path if manager_path else txt_not_found, COLOR_CYAN)
    if manager_path and os.path.isfile(manager_path):
        lbl, col = _format_orch_status_label(get_mgr_orch_status(manager_path))
        _kv(lbl_orch, lbl, col)

    # 2. Antigravity CLI
    _kv(t("CLI:", "CLI:"), agy_path if agy_path else txt_not_found, COLOR_CYAN)
    if agy_path and os.path.isfile(agy_path):
        lbl, col = _format_orch_status_label(get_agy_orch_status(agy_path))
        _kv(lbl_orch, lbl, col)

    # 3. IDE / VS Code bundled backend
    _kv(t("Backend:", "捆绑后端:"), vscode_agy_path if vscode_agy_path else txt_not_found, COLOR_CYAN)
    if vscode_agy_path and os.path.isfile(vscode_agy_path):
        if _same_file_path(agy_path, vscode_agy_path):
            _kv(lbl_orch, t("same binary as CLI", "与 CLI 为同一二进制"), COLOR_DIM)
        else:
            lbl, col = _format_orch_status_label(get_agy_orch_status(vscode_agy_path))
            _kv(lbl_orch, lbl, col)
    print()


def _run_orchestrator_menu(manager_path, agy_path, vscode_agy_path):
    """Standalone interactive submenu for Orchestrator role candidate unlocking."""
    while True:
        clear_screen()
        print_banner()
        _print_orchestrator_targets(manager_path, agy_path, vscode_agy_path)

        print_menu_section(t("ORCHESTRATOR ROLE UNLOCK", "ORCHESTRATOR 角色解限（独立功能）"))
        print_menu_row(
            "1",
            t("Unlock Antigravity APP", "解限 Antigravity APP"),
            t("language_server embedded renderer", "内嵌渲染器 main.js"),
            COLOR_MAGENTA,
        )
        print_menu_row(
            "2",
            t("Unlock Antigravity CLI (agy)", "解限 Antigravity CLI (agy)"),
            t("Go CLI + embedded Hub UI", "CLI 角色逻辑与内嵌 Hub"),
            COLOR_MAGENTA,
        )
        print_menu_row(
            "3",
            t("Unlock IDE / VS Code backend", "解限 IDE / VS Code 捆绑后端"),
            t("~/.gemini/bin/agy binary", "~/.gemini/bin/agy 后端"),
            COLOR_MAGENTA,
        )
        print_menu_row(
            "4",
            t("Unlock all detected targets", "一键解限全部已定位目标"),
            t("APP + CLI + bundled backend", "批量解限全部已发现目标"),
            COLOR_GREEN,
        )
        print_menu_row(
            "5",
            t("Restore from .agybak backup", "从 .agybak 备份还原"),
            t("reverts entire binary to original", "将二进制恢复为官方原版"),
            COLOR_YELLOW,
        )
        print()
        print_menu_row("0", t("Back", "返回"), t("return to main menu", "返回主菜单"), COLOR_RED)
        print_menu_footer(t(
            "Independent of PATCH (1-4); order does not matter and original .agybak is preserved.",
            "与「应用补丁 (1-4)」完全独立，执行顺序任意，自动保留纯净 .agybak 原始备份。",
        ))

        sub_choice = _read_console_line(
            color(t("\n  Select option > ", "\n  请选择操作编号 > "), COLOR_CYAN, COLOR_BOLD)
        ).strip()
        if sub_choice == "0":
            return manager_path, agy_path, vscode_agy_path
        if sub_choice == "":
            continue
        if sub_choice not in ("1", "2", "3", "4", "5"):
            print()
            err(t("Invalid choice", "无效的选项编号"))
            print()
            pause(t("  Press Enter to continue...", "  按 Enter 键继续..."))
            continue

        clear_screen()
        print_banner()
        if sub_choice == "1":
            if manager_path and os.path.isfile(manager_path):
                do_patch_manager_orchestrator(manager_path)
            else:
                new_p = offer_download_and_block("Antigravity APP", target_type="manager")
                if new_p:
                    manager_path = new_p
                    do_patch_manager_orchestrator(manager_path)
        elif sub_choice == "2":
            if agy_path and os.path.isfile(agy_path):
                do_patch_agy_orchestrator(agy_path, copy_to_user_bin=True)
            else:
                new_p = offer_download_and_block("Antigravity CLI", target_type="agy")
                if new_p:
                    agy_path = new_p
                    do_patch_agy_orchestrator(agy_path, copy_to_user_bin=True)
        elif sub_choice == "3":
            if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
                vscode_agy_path = find_gemini_antigravity_binary()
            if vscode_agy_path and os.path.isfile(vscode_agy_path):
                do_patch_agy_orchestrator(vscode_agy_path, copy_to_user_bin=False)
            else:
                err(t(
                    f"Bundled backend binary not found ({describe_gemini_binary_path()}).",
                    f"未找到捆绑后端二进制（{describe_gemini_binary_path()}）。",
                ))
                hint(t(
                    "Start Antigravity IDE / VS Code extension once to download it, or set it via Option 12 -> 5.",
                    "请先启动一次 Antigravity IDE 或 VS Code 扩展使其完成下载，或通过主菜单 12 -> 5 手动指定。",
                ))
        elif sub_choice == "4":
            if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
                vscode_agy_path = find_gemini_antigravity_binary()
            targets = []
            if manager_path and os.path.isfile(manager_path):
                targets.append(("APP", manager_path))
            if agy_path and os.path.isfile(agy_path):
                targets.append(("CLI", agy_path))
            if (
                vscode_agy_path
                and os.path.isfile(vscode_agy_path)
                and not _same_file_path(agy_path, vscode_agy_path)
            ):
                targets.append(("BACKEND", vscode_agy_path))

            if not targets:
                warn(t(
                    "No Antigravity APP, CLI, or bundled backend targets were detected.",
                    "未自动检测到任何 Antigravity APP、CLI 或捆绑后端目标。",
                ))
                hint(t("Specify a target path via Option 12 first.", "请先通过主菜单 12 手动指定目标路径。"))
            else:
                succeeded = 0
                for idx, (kind, target_path) in enumerate(targets, 1):
                    if idx > 1:
                        print()
                    label = {
                        "APP": "ANTIGRAVITY APP",
                        "CLI": "ANTIGRAVITY CLI",
                        "BACKEND": t("IDE / VS CODE BUNDLED BACKEND", "IDE / VS CODE 捆绑后端"),
                    }[kind]
                    print_menu_section(f"[{idx}/{len(targets)}] {label}")
                    if kind == "APP":
                        if do_patch_manager_orchestrator(target_path):
                            succeeded += 1
                    elif kind == "CLI":
                        if do_patch_agy_orchestrator(target_path, copy_to_user_bin=True):
                            succeeded += 1
                    else:
                        if do_patch_agy_orchestrator(target_path, copy_to_user_bin=False):
                            succeeded += 1
                print()
                ok(t(
                    f"Orchestrator batch unlock finished: {succeeded}/{len(targets)} target(s) succeeded.",
                    f"Orchestrator 批量解限完成：{succeeded}/{len(targets)} 个目标成功。",
                ))
        elif sub_choice == "5":
            if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
                vscode_agy_path = find_gemini_antigravity_binary()
            restorable = []
            if manager_path and os.path.isfile(manager_path) and os.path.exists(manager_path + ".agybak"):
                restorable.append(("APP", manager_path))
            if agy_path and os.path.isfile(agy_path) and os.path.exists(agy_path + ".agybak"):
                restorable.append(("CLI", agy_path))
            if (
                vscode_agy_path
                and os.path.isfile(vscode_agy_path)
                and os.path.exists(vscode_agy_path + ".agybak")
                and not _same_file_path(agy_path, vscode_agy_path)
            ):
                restorable.append(("BACKEND", vscode_agy_path))

            if not restorable:
                warn(t(
                    "No .agybak backups found for any Orchestrator target.",
                    "未找到任何 Orchestrator 目标的 .agybak 备份文件。",
                ))
            else:
                hint(t(
                    "Note: restoring .agybak reverts the entire binary to original (including eligibility patches if applied).",
                    "提示：从 .agybak 还原会将对应二进制完整恢复为官方原版（若同时打了资格补丁也会一并还原）。",
                ))
                for idx, (kind, target_path) in enumerate(restorable, 1):
                    print()
                    label = {
                        "APP": "ANTIGRAVITY APP",
                        "CLI": "ANTIGRAVITY CLI",
                        "BACKEND": t("IDE / VS CODE BUNDLED BACKEND", "IDE / VS CODE 捆绑后端"),
                    }[kind]
                    print_menu_section(f"[{idx}/{len(restorable)}] {label}")
                    if kind == "APP":
                        do_restore_manager(target_path)
                    else:
                        do_restore_agy(target_path)

        print()
        pause(t("  Press Enter to return to Orchestrator menu...", "  按 Enter 键返回 Orchestrator 菜单..."))


def do_patch_vscode_flow(vscode_path, vscode_agy_path, set_js_cb=None, set_agy_cb=None):
    """Patch the google.google-antigravity VS Code extension (extension.js) and
    its downloaded backend binary in ~/.gemini/bin (antigravity / agy).

    Patching is blocked until BOTH extension.js and the backend binary are found."""
    from patcher.agy.patcher import do_patch_agy

    # --- 0. Pre-flight check: both target files must exist ---
    if not vscode_path or not os.path.isfile(vscode_path):
        vscode_path = find_extension_js()
        if vscode_path and set_js_cb:
            set_js_cb(vscode_path)

    if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
        vscode_agy_path = find_gemini_antigravity_binary()
        if vscode_agy_path and set_agy_cb:
            set_agy_cb(vscode_agy_path)

    missing = []
    if not vscode_path or not os.path.isfile(vscode_path):
        missing.append(t("extension.js (VS Code extension 'google.google-antigravity')", "extension.js（VS Code 扩展 'google.google-antigravity'）"))
    if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
        missing.append(t(f"agy binary ({describe_gemini_binary_path()})", f"agy 后端二进制 ({describe_gemini_binary_path()})"))

    if missing:
        err(t(
            "Antigravity VS Code Patch blocked — required files not found:",
            "无法执行 VS Code 扩展修补 — 未找到以下必需文件：",
        ))
        for m in missing:
            err(f"  - {m}")
        hint(t("Install the 'Google Antigravity' extension in VS Code first", "请先在 VS Code 中安装 'Google Antigravity' 扩展"))
        hint(t("(Extensions view -> search 'Antigravity' -> Install),", "（扩展视图 -> 搜索 'Antigravity' -> 安装），"))
        hint(t("run it once — it downloads the binary to ~/.gemini/bin automatically.", "启动运行一次，使扩展自动下载后端二进制至 ~/.gemini/bin。"))
        return False

    # --- 1. Patch extension.js ---
    if not do_patch_vscode(vscode_path):
        return False

    # --- 2. Patch ~/.gemini/bin/antigravity (or agy): auth + CLI gates ---
    print()
    info(t(f"Found downloaded binary: {color(vscode_agy_path, COLOR_CYAN)}", f"已定位扩展下载的后端二进制: {color(vscode_agy_path, COLOR_CYAN)}"))
    from patcher.ide.backend import patch_backend_binary
    try:
        patch_backend_binary(vscode_agy_path)
        ok(t(f"Extension backend patched: {vscode_agy_path}", f"扩展后端二进制修补完成: {vscode_agy_path}"))
    except LookupError:
        # Fallback for legacy standalone CLI binaries without embedded MANAGER_GATE
        do_patch_agy(vscode_agy_path)
    except (OSError, ValueError) as e:
        err(t(f"Extension backend patch failed: {e}", f"扩展后端二进制修补失败: {e}"))
        return False
    return True


def run_cli(argv=None):
    main_js_path = ""
    manager_path = ""
    agy_path = ""
    vscode_path = ""
    vscode_agy_path = ""
    searched = False

    raw_args = sys.argv[1:] if argv is None else list(argv)

    # 1. Inspect command-line arguments
    if raw_args:
        args = [a for a in raw_args if a not in ("--rollback", "-r")]
        if args:
            arg = " ".join(args)
            # Detect target product type from argument path
            ide_path = resolve_target_path(arg)
            if ide_path and os.path.isdir(ide_path):
                ide_path = find_main_js(ide_path)
            
            if ide_path and os.path.isfile(ide_path) and ide_path.endswith("main.js"):
                main_js_path = ide_path
            else:
                # Try as Antigravity APP (language_server)
                mgr_path = resolve_manager_path(arg)
                if mgr_path and os.path.isfile(mgr_path):
                    manager_path = mgr_path
                else:
                    # Try as Antigravity CLI (agy)
                    agy_p = resolve_agy_path(arg)
                    if agy_p and os.path.isfile(agy_p):
                        agy_path = agy_p
                    else:
                        err(t(f"Provided path does not exist or invalid: {arg}", f"提供的路径不存在或无效: {arg}"))

    # 2. Check current working directory for main.js (Antigravity IDE)
    if not main_js_path and not manager_path and not agy_path:
        local = os.path.join(os.getcwd(), "main.js")
        if os.path.exists(local):
            main_js_path = local
            info(t("Found main.js in current directory", "在当前目录发现 main.js"))

    # 3. Auto-discover standard installations on the system
    if not main_js_path and not manager_path and not agy_path:
        info(t("Searching for installations...", "正在自动搜索本地客户端安装路径..."))
        searched = True

        ide_root = find_install_root()
        if ide_root:
            main_js_path = find_main_js(ide_root)

        manager_path = find_manager_binary()
        agy_path = find_agy_binary()

    # Always discover the VS Code extension and its ~/.gemini/bin binary independently
    # since it lives in its own extension directory regardless of standalone installs.
    if not vscode_path or not vscode_agy_path:
        if not searched:
            info(t("Searching for installations...", "正在自动搜索本地客户端安装路径..."))
        if not vscode_path:
            vscode_path = find_extension_js()
        if not vscode_agy_path:
            vscode_agy_path = find_gemini_antigravity_binary()

    # If no targets were auto-detected, offer download page or manual path entry
    if not main_js_path and not manager_path and not agy_path:
        warn(t("No installations found automatically.", "未能自动检测到已安装的客户端。"))
        hint(t(f"Download URL: {color(DOWNLOAD_URL, COLOR_CYAN)}", f"官方下载页面: {color(DOWNLOAD_URL, COLOR_CYAN)}"))
        print()
        print_menu_row("1", t("Open download page in browser", "在浏览器中打开下载页面"), DOWNLOAD_URL, COLOR_GREEN)
        print_menu_row("2", t("Specify path to installed software", "手动指定已安装的软件路径"), t("manual path selection", "手动输入路径"), COLOR_CYAN)
        print_menu_row("0", t("Skip for now (go to main menu)", "暂时跳过（直接进入主菜单）"), "", COLOR_YELLOW)
        print()

        act = _read_console_line(color(t("  Select option > ", "  请选择操作编号 > "), COLOR_CYAN, COLOR_BOLD)).strip()
        if act == "1":
            webbrowser.open(DOWNLOAD_URL)
            ok(t(f"Opening: {color(DOWNLOAD_URL, COLOR_CYAN)}", f"正在打开: {color(DOWNLOAD_URL, COLOR_CYAN)}"))
            print()
        elif act == "2":
            print()
            hint(t("Please specify the path to Antigravity IDE, Antigravity APP, or agy.", "请输入 Antigravity IDE、Antigravity APP 或 agy 的安装路径。"))
            print_path_examples()
            raw = _read_console_line(color(t("\n  Path > ", "\n  路径 > "), COLOR_CYAN, COLOR_BOLD)).strip()
            if raw:
                ide_path = resolve_target_path(raw)
                if ide_path and os.path.isdir(ide_path):
                    ide_path = find_main_js(ide_path)
                
                if ide_path and os.path.isfile(ide_path) and ide_path.endswith("main.js"):
                    main_js_path = ide_path
                else:
                    mgr_path = resolve_manager_path(raw)
                    if mgr_path and os.path.isfile(mgr_path):
                        manager_path = mgr_path
                    else:
                        agy_p = resolve_agy_path(raw)
                        if agy_p and os.path.isfile(agy_p):
                            agy_path = agy_p

    # Auto-check for updates asynchronously on startup (non-blocking)
    start_background_update_check()

    redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path=vscode_path,
                       vscode_agy_path=vscode_agy_path, show_search_line=searched)

    while True:
        print_menu_section(t("PATCH", "应用补丁 (PATCH)"))
        print_menu_row("1", t("Antigravity IDE patch", "修补 Antigravity IDE"), t("bypass region lock (isGoogleInternal)", "解除 main.js 与捆绑后端门控"), COLOR_GREEN)
        print_menu_row("2", t("Antigravity APP patch", "修补 Antigravity APP"), t("patch language_server (auth + client)", "修补 language_server 认证与资格门控"), COLOR_GREEN)
        print_menu_row("3", t("Antigravity CLI (agy) patch", "修补 Antigravity CLI (agy)"), t("unlock agy CLI eligibility gates", "解除 agy 资格与内嵌服务门控"), COLOR_GREEN)
        print_menu_row("4", t("Antigravity VS Code Patch", "修补 Antigravity VS Code 扩展"), t("patch google.google-antigravity extension.js + agy binary", "修补 extension.js 与 agy 后端"), COLOR_GREEN)

        print_menu_section(t("ORCHESTRATOR", "ORCHESTRATOR 角色解限（独立功能）"))
        print_menu_row("5", t("Orchestrator role unlock", "Orchestrator 角色解限"), t("APP / CLI / backend (or press O)", "独立解限 APP / CLI / 捆绑后端 (或按 O)"), COLOR_MAGENTA)

        print_menu_section(t("RESTORE", "还原备份 (RESTORE)"))
        print_menu_row("6", "Antigravity IDE", t("from backup", "从备份还原"), COLOR_YELLOW)
        print_menu_row("7", "Antigravity APP", t("from backup", "从备份还原"), COLOR_YELLOW)
        print_menu_row("8", "Antigravity CLI", t("from backup", "从备份还原"), COLOR_YELLOW)
        print_menu_row("9", t("Antigravity VS Code extension", "Antigravity VS Code 扩展"), t("from backup", "从备份还原"), COLOR_YELLOW)

        print_menu_section(t("TOOLS", "辅助工具 (TOOLS)"))
        print_menu_row("10", t("Check for updates", "检查更新"), t("check GitHub releases", "检查 GitHub 最新版本"), COLOR_CYAN)
        print_menu_row("11", t("Open GitHub repository", "打开 GitHub 仓库"), t("source & updates", "源码与更新发布"), COLOR_CYAN)
        print_menu_row("12", t("Select custom path", "自定义目标路径"), t("override auto-detected target", "手动覆盖自动检测路径"), COLOR_CYAN)
        print_menu_row("13", t("About program", "关于本程序"), t("information & author links", "版本信息与致谢"), COLOR_CYAN)
        print_menu_row("14", t("Language / 切换中文", "语言切换 / Language"), t("English -> 简体中文 (or press L)", "简体中文 -> English (或按 L)"), COLOR_CYAN)

        print()
        print_menu_row("0", t("Exit", "退出"), t("quit the patcher", "退出补丁工具"), COLOR_RED)
        print_menu_footer(t("Tip: patches are reversible — use RESTORE any time.", "提示：所有补丁均支持无损还原 — 可随时使用「还原备份」恢复。"))

        choice = _read_console_line(color(t("\n  Select option > ", "\n  请选择操作编号 > "), COLOR_CYAN, COLOR_BOLD)).strip()
        print()

        if choice == "0":
            return

        # Empty input: redraw the menu without exiting
        if choice == "":
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue

        low_choice = choice.lower()
        if low_choice in ("14", "l", "lang"):
            toggle_lang(persist=True)
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue
        if low_choice in ("zh", "cn", "en"):
            set_lang(low_choice, persist=True)
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue
        if low_choice in ("5", "o", "orch", "orchestrator"):
            manager_path, agy_path, vscode_agy_path = _run_orchestrator_menu(
                manager_path, agy_path, vscode_agy_path
            )
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue

        valid_choices = {str(i) for i in range(1, 14) if i != 5}
        if choice not in valid_choices:
            err(t("Invalid choice", "无效的选项编号"))
            print()
            pause()
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue

        handled = True
        clear_screen()
        print_banner()

        if choice == "1":
            if main_js_path and os.path.isfile(main_js_path):
                do_patch(main_js_path, show_search_line=searched)
            else:
                new_p = offer_download_and_block("Antigravity IDE", target_type="ide")
                if new_p:
                    main_js_path = new_p
                    searched = False
                    do_patch(main_js_path, show_search_line=searched)
        elif choice == "2":
            if manager_path and os.path.isfile(manager_path):
                do_patch_manager(manager_path)
            else:
                new_p = offer_download_and_block("Antigravity APP", target_type="manager")
                if new_p:
                    manager_path = new_p
                    searched = False
                    do_patch_manager(manager_path)
        elif choice == "3":
            if agy_path and os.path.isfile(agy_path):
                do_patch_agy(agy_path)
            else:
                new_p = offer_download_and_block("Antigravity CLI", target_type="agy")
                if new_p:
                    agy_path = new_p
                    searched = False
                    do_patch_agy(agy_path)
        elif choice == "4":
            do_patch_vscode_flow(vscode_path, vscode_agy_path,
                                 set_js_cb=set_vscode_path, set_agy_cb=set_vscode_agy_path)
        elif choice == "6":
            if main_js_path:
                do_restore(main_js_path, show_search_line=searched)
            else:
                err(t("Antigravity IDE path is not set. Please select custom path (Option 12) first.", "尚未设置 Antigravity IDE 路径，请先通过菜单 12 手动指定路径。"))
        elif choice == "7":
            if manager_path:
                do_restore_manager(manager_path)
            else:
                err(t("Antigravity APP (language_server) path is not set. Please select custom path (Option 12) first.", "尚未设置 Antigravity APP (language_server) 路径，请先通过菜单 12 手动指定路径。"))
        elif choice == "8":
            if agy_path:
                do_restore_agy(agy_path)
            else:
                err(t("Antigravity CLI path is not set. Please select custom path (Option 12) first.", "尚未设置 Antigravity CLI 路径，请先通过菜单 12 手动指定路径。"))
        elif choice == "9":
            if vscode_path:
                do_restore_vscode(vscode_path)
            else:
                err(t("Antigravity VS Code extension path is not set. Please select custom path (Option 12) first.", "尚未设置 Antigravity VS Code 扩展路径，请先通过菜单 12 手动指定路径。"))
        elif choice == "10":
            check_for_updates(silent=False)
        elif choice == "11":
            print_target_info(main_js_path, manager_path, agy_path, vscode_path=vscode_path,
                              vscode_agy_path=vscode_agy_path, show_search_line=searched)
            print()
            if confirmed(t("Open GitHub repository in browser?", "是否在浏览器中打开 GitHub 仓库？")):
                webbrowser.open(GITHUB_REPO_URL)
                ok(t(f"Opening: {color(GITHUB_REPO_URL, COLOR_CYAN)}", f"正在打开: {color(GITHUB_REPO_URL, COLOR_CYAN)}"))
            else:
                cancel(t("Cancelled.", "已取消。"))
        elif choice == "12":
            while True:
                redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                                   vscode_agy_path, show_search_line=searched)
                print_menu_section(t("SELECT CUSTOM PATH", "选择自定义目标路径"))
                print_menu_row("1", t("Antigravity IDE path", "Antigravity IDE 路径"), t("folder or main.js", "安装目录或 main.js"), COLOR_GREEN)
                print_menu_row("2", t("Antigravity APP path", "Antigravity APP 路径"), t("folder or language_server binary", "应用目录或 language_server"), COLOR_GREEN)
                print_menu_row("3", t("Antigravity CLI path", "Antigravity CLI 路径"), t("agy.exe or folder", "agy 二进制文件或所在目录"), COLOR_GREEN)
                print_menu_row("4", t("VS Code extension path (JS)", "VS Code 扩展脚本路径 (JS)"), t("extension.js or extensions folder", "extension.js 或扩展目录"), COLOR_GREEN)
                print_menu_row("5", t("VS Code binary path (agy)", "VS Code 后端二进制路径 (agy)"), t("agy/antigravity binary in ~/.gemini/bin", "~/.gemini/bin 下的后端二进制"), COLOR_GREEN)
                print()
                print_menu_row("0", t("Back", "返回"), t("return to main menu", "返回主菜单"), COLOR_RED)
                print_menu_footer(t("Leaves auto-detection results intact for other targets.", "仅覆盖当前所选目标，不影响其他目标的自动检测结果。"))

                sub_choice = _read_console_line(color(t("\n  Select option > ", "\n  请选择操作编号 > "), COLOR_CYAN, COLOR_BOLD)).strip()
                if sub_choice == "0":
                    handled = False
                    break

                if sub_choice == "1":
                     print()
                     hint(t("Enter the path to Antigravity IDE folder or main.js file.", "请输入 Antigravity IDE 安装目录或 main.js 文件路径。"))
                     print_path_examples()
                     raw = _read_console_line(color(t("\n  IDE Path > ", "\n  IDE 路径 > "), COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_target_path(raw)
                         if new_path and os.path.exists(new_path):
                             if os.path.isdir(new_path):
                                 new_path = find_main_js(new_path)
                             if new_path and os.path.isfile(new_path):
                                 main_js_path = new_path
                                 searched = False
                                 ok(t("Antigravity IDE path updated!", "Antigravity IDE 路径已更新！"))
                             else:
                                 err(t("Could not resolve a valid Antigravity IDE target (main.js not found).", "无法解析有效的 Antigravity IDE 目标（未找到 main.js）。"))
                         else:
                             err(t("Path does not exist.", "指定的路径不存在。"))
                     print()
                     pause()
                elif sub_choice == "2":
                     print()
                     hint(t("Enter the path to Antigravity APP folder or language_server binary.", "请输入 Antigravity APP 应用目录或 language_server 二进制路径。"))
                     print_path_examples()
                     raw = _read_console_line(color(t("\n  Antigravity APP Path > ", "\n  Antigravity APP 路径 > "), COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_manager_path(raw)
                         if new_path and os.path.isfile(new_path):
                             manager_path = new_path
                             searched = False
                             ok(t("Antigravity APP path updated!", "Antigravity APP 路径已更新！"))
                         else:
                             err(t("Could not resolve a valid Antigravity APP target (language_server not found).", "无法解析有效的 Antigravity APP 目标（未找到 language_server）。"))
                     print()
                     pause()
                elif sub_choice == "3":
                     print()
                     hint(t("Enter the path to the agy binary (agy.exe) or its folder.", "请输入 agy 二进制文件（如 agy.exe）或其所在目录路径。"))
                     print_path_examples()
                     raw = _read_console_line(color(t("\n  AGY Path > ", "\n  AGY 路径 > "), COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_agy_path(raw)
                         if new_path and os.path.isfile(new_path):
                             agy_path = new_path
                             searched = False
                             ok(t("Antigravity CLI path updated!", "Antigravity CLI 路径已更新！"))
                         else:
                             err(t("Could not resolve a valid Antigravity CLI target.", "无法解析有效的 Antigravity CLI 目标。"))
                     print()
                     pause()
                elif sub_choice == "4":
                     print()
                     hint(t("Enter the path to extension.js, the google.google-antigravity-*", "请输入 extension.js、google.google-antigravity-* 扩展目录"))
                     hint(t("extension folder, or the .vscode/extensions root folder.", "或 .vscode/extensions 根目录的路径。"))
                     raw = _read_console_line(color(t("\n  VS Code Extension Path (JS) > ", "\n  VS Code 扩展脚本路径 (JS) > "), COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_extension_path(raw)
                         if new_path and os.path.isfile(new_path):
                             vscode_path = new_path
                             searched = False
                             ok(t("Antigravity VS Code extension path updated!", "Antigravity VS Code 扩展路径已更新！"))
                         else:
                             err(t("Could not resolve a valid VS Code extension target (extension.js not found).", "无法解析有效的 VS Code 扩展目标（未找到 extension.js）。"))
                     print()
                     pause()
                elif sub_choice == "5":
                     print()
                     hint(t("Enter the path to the agy/antigravity binary downloaded", "请输入由扩展下载的 agy/antigravity 后端二进制路径"))
                     hint(t(f"by the extension ({describe_gemini_binary_path()}) or any agy file.", f"（如 {describe_gemini_binary_path()}）或任意 agy 文件。"))
                     raw = _read_console_line(color(t("\n  VS Code Binary Path (agy) > ", "\n  VS Code 后端二进制路径 (agy) > "), COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_agy_path(raw)
                         if new_path and os.path.isfile(new_path):
                             vscode_agy_path = new_path
                             searched = False
                             ok(t("VS Code agy binary path updated!", "VS Code agy 二进制路径已更新！"))
                         else:
                             err(t("Could not resolve a valid VS Code agy binary target.", "无法解析有效的 VS Code agy 二进制目标。"))
                     print()
                     pause()
            handled = False
        elif choice == "13":
            show_about()

        print()

        if handled:
            pause()
        redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                           vscode_agy_path, show_search_line=searched)
