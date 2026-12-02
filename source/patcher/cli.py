import os
import sys
import webbrowser
import locale

from patcher.constants import (
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_YELLOW,
    COLOR_RED,
    COLOR_BOLD,
    COLOR_DIM,
    COLOR_WHITE,
    COLOR_UNDERLINE,
    DOWNLOAD_URL,
    GITHUB_REPO,
    GITHUB_REPO_URL,
    VERSION,
)
from patcher.utils.console import (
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
    do_patch_agy,
    do_restore_agy,
)

from patcher.manager.discovery import find_manager_binary, resolve_manager_path, get_antigravity_version
from patcher.manager.patcher import (
    get_detailed_status as get_mgr_detailed_status,
    do_patch_manager,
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


def pause(prompt="  Press Enter to return to menu..."):
    print(color(prompt, COLOR_DIM), end="", flush=True)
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

    hint("Usage examples with custom path:")
    print(f"      Windows: {color(windows_example, COLOR_YELLOW)}")
    print(f"      macOS:   {color(macos_example, COLOR_YELLOW)}")
    print(f"      Linux:   {color(linux_example, COLOR_YELLOW)}")


def print_path_examples():
    windows_path = r"C:\Users\Name\AppData\Local\Programs\Antigravity IDE"
    macos_path = "/Applications/Antigravity IDE.app"
    linux_path = "/usr/share/antigravity-ide"

    hint("Path examples:")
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
        "cp1251",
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
    """Возвращает True, если пользователь ответил 'y'."""
    return prompt_yn(question) in ("y", "yes", "\u0434", "\u0434\u0430")


def offer_download_and_block(software_name="Antigravity", target_type=None):
    err(f"{software_name} path is not set or software is not installed.")
    err("Patching attempt blocked.")
    hint(f"Download URL: {color(DOWNLOAD_URL, COLOR_CYAN)}")
    print()
    print_menu_row("1", "Open download page in browser", DOWNLOAD_URL, COLOR_GREEN)
    print_menu_row("2", f"Specify path to installed {software_name}", "manual path selection", COLOR_CYAN)
    print_menu_row("0", "Return to main menu", "", COLOR_RED)
    print()

    action = input(color("  Select option > ", COLOR_CYAN, COLOR_BOLD)).strip()
    if action == "1":
        webbrowser.open(DOWNLOAD_URL)
        ok(f"Opening: {color(DOWNLOAD_URL, COLOR_CYAN)}")
        return None
    elif action == "2":
        print()
        hint(f"Enter the path to {software_name}.")
        print_path_examples()
        raw = input(color(f"\n  {software_name} Path > ", COLOR_CYAN, COLOR_BOLD)).strip()
        if raw:
            if target_type == "ide" or software_name == "Antigravity IDE":
                new_path = resolve_target_path(raw)
                if new_path and os.path.isdir(new_path):
                    new_path = find_main_js(new_path)
                if new_path and os.path.isfile(new_path) and new_path.endswith("main.js"):
                    ok(f"{software_name} path updated!")
                    return new_path
                else:
                    err(f"Could not resolve a valid {software_name} target (main.js not found).")
            elif target_type == "manager" or software_name == "Antigravity 2.0":
                new_path = resolve_manager_path(raw)
                if new_path and os.path.isfile(new_path):
                    ok(f"{software_name} path updated!")
                    return new_path
                else:
                    err(f"Could not resolve a valid {software_name} target (language_server not found).")
            elif target_type == "agy" or software_name == "Antigravity CLI":
                new_path = resolve_agy_path(raw)
                if new_path and os.path.isfile(new_path):
                    ok(f"{software_name} path updated!")
                    return new_path
                else:
                    err(f"Could not resolve a valid {software_name} target.")
            else:
                p = resolve_target_path(raw) or resolve_manager_path(raw) or resolve_agy_path(raw)
                if p and os.path.exists(p):
                    ok("Path updated!")
                    return p
                else:
                    err("Invalid path provided.")
        return None
    else:
        cancel("Cancelled.")
        return None


def _kv(label, value_text, value_color):
    """Отформатированная пара ключ/значение с выравниванием меток."""
    print(f"      {label:<9}{color(value_text, value_color)}")


def _format_agy_patch_label(path):
    st, _ = get_agy_status(path)
    if st == "patched":
        return "already patched", COLOR_GREEN
    if st == "partial":
        return "partially patched (run PATCH -> 3 to complete)", COLOR_YELLOW
    if st == "unpatched":
        return "not patched", COLOR_YELLOW
    return "unsupported build (signature not found)", COLOR_RED


def _format_vscode_backend_label(path):
    try:
        from patcher.ide.backend import transform_backend
        with open(path, "rb") as f:
            data = f.read()
        _, state, _ = transform_backend(data)
        if state == "patched":
            return "already patched (auth + CLI)", COLOR_GREEN
        if state == "partial":
            return "partially patched (run PATCH -> 4 to complete)", COLOR_YELLOW
        return "not patched", COLOR_YELLOW
    except LookupError:
        return _format_agy_patch_label(path)
    except OSError:
        return "unreadable", COLOR_RED


def _format_mgr_patch_label(path):
    detail = get_mgr_detailed_status(path)
    st = detail["status"]
    cstate = detail["client_state"]
    if st == "patched":
        if cstate == "patched":
            return "already patched (auth + client gate)", COLOR_GREEN
        return "already patched", COLOR_GREEN
    if st == "partial":
        if detail["auth_state"] == "patched":
            return "partially patched (missing client gate — run PATCH -> 2)", COLOR_YELLOW
        return "partially patched (run PATCH -> 2 to complete)", COLOR_YELLOW
    if st == "unpatched":
        if detail["backup_stale"]:
            return "not patched (app updated — re-apply patch)", COLOR_YELLOW
        return "not patched", COLOR_YELLOW
    return "unsupported build (signature not found)", COLOR_RED


def print_target_info(main_js_path, manager_path="", agy_path="", vscode_path="", vscode_agy_path="", show_search_line=False):
    if show_search_line:
        info("Searching for installations...")

    # 1. Antigravity IDE Info
    print_menu_section("ANTIGRAVITY IDE")
    _kv("Target:", main_js_path if main_js_path else "Not found", COLOR_CYAN)
    if main_js_path and os.path.exists(main_js_path):
        try:
            with open(main_js_path, "r", encoding="utf-8", newline="") as f:
                content = f.read()
            _kv("Status:", "found", COLOR_GREEN)
            patched = is_already_patched(content)
            from patcher.ide.backend import bundle_status
            bundled = bundle_status(main_js_path)
            patched = patched and all(state == "patched" for state in bundled.values())
            _kv("Patch:", "already patched" if patched else "not patched",
                COLOR_GREEN if patched else COLOR_YELLOW)
            for component, state in bundled.items():
                c_col = COLOR_GREEN if state == "patched" else (COLOR_RED if state in ("unsupported", "missing") else COLOR_YELLOW)
                _kv(component + ":", state, c_col)
        except Exception:
            _kv("Status:", "unreadable", COLOR_RED)
            _kv("Patch:", "unreadable", COLOR_RED)

        ver_str, _ = get_ag_version(main_js_path)
        _kv("Version:", ver_str if ver_str else "not detected",
            COLOR_GREEN if ver_str else COLOR_YELLOW)

        size = file_size(main_js_path)
        _kv("Size:", format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv("Status:", "not found", COLOR_YELLOW)

    print()

    # 2. Antigravity 2.0 Info
    print_menu_section("ANTIGRAVITY 2.0")
    _kv("Target:", manager_path if manager_path else "Not found", COLOR_CYAN)
    if manager_path and os.path.isfile(manager_path):
        _kv("Status:", "found", COLOR_GREEN)
        mgr_label, mgr_color = _format_mgr_patch_label(manager_path)
        _kv("Patch:", mgr_label, mgr_color)

        ver_str = get_antigravity_version(manager_path)
        _kv("Version:", ver_str if ver_str else "not detected",
            COLOR_GREEN if ver_str else COLOR_YELLOW)

        size = file_size(manager_path)
        _kv("Size:", format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv("Status:", "not found", COLOR_YELLOW)

    print()

    # 3. Antigravity CLI Info
    print_menu_section("ANTIGRAVITY CLI")
    _kv("Target:", agy_path if agy_path else "Not found", COLOR_CYAN)
    if agy_path and os.path.isfile(agy_path):
        _kv("Status:", "found", COLOR_GREEN)
        agy_label, agy_color = _format_agy_patch_label(agy_path)
        _kv("Patch:", agy_label, agy_color)
        size = file_size(agy_path)
        _kv("Size:", format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv("Status:", "not found", COLOR_YELLOW)

    print()

    # 4. Antigravity VS Code Extension Info (extension.js + бинарь agy)
    print_menu_section("ANTIGRAVITY VS CODE EXTENSION")
    _kv("Target:", vscode_path if vscode_path else "Not found", COLOR_CYAN)
    if vscode_path and os.path.isfile(vscode_path):
        _kv("Status:", "found", COLOR_GREEN)
        try:
            with open(vscode_path, "r", encoding="utf-8") as f:
                content = f.read()
            patched = is_vscode_patched(content)
            _kv("Patch:", "already patched" if patched else "not patched",
                COLOR_GREEN if patched else COLOR_YELLOW)
        except Exception:
            _kv("Patch:", "unreadable", COLOR_RED)
        size = file_size(vscode_path)
        _kv("Size:", format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv("Status:", "not found", COLOR_YELLOW)

    print()

    _kv("AGY Bin:", vscode_agy_path if vscode_agy_path else "Not found", COLOR_CYAN)
    if vscode_agy_path and os.path.isfile(vscode_agy_path):
        _kv("Status:", "found", COLOR_GREEN)
        vbin_label, vbin_color = _format_vscode_backend_label(vscode_agy_path)
        _kv("Patch:", vbin_label, vbin_color)
        size = file_size(vscode_agy_path)
        _kv("Size:", format_bytes(size), COLOR_GREEN if size > 0 else COLOR_YELLOW)
    else:
        _kv("Status:", "not found", COLOR_YELLOW)


def show_about():
    clear_screen()
    print_banner()
    print_menu_section("ABOUT OPEN AG PATCHER")
    print()
    print(f"  {color('Open AG Patcher', COLOR_BOLD, COLOR_CYAN)} v{VERSION}")
    print("  Open-source client-side gate patcher for Antigravity products:")
    print("  Antigravity IDE, Antigravity 2.0 (language_server), Antigravity CLI (agy),")
    print("  and the Google Antigravity VS Code extension.")
    print()
    hint("Features:")
    print(f"   • {color('Antigravity IDE patch', COLOR_GREEN)} — main.js isGoogleInternal bypass")
    print(f"   • {color('Antigravity 2.0 patch', COLOR_GREEN)} — language_server dual-gate patch (2.35.1+ / 2.37.0+)")
    print(f"   • {color('Antigravity CLI patch', COLOR_GREEN)} — agy eligibility check bypass")
    print(f"   • {color('Backup & Restore', COLOR_GREEN)}     — atomic, verifiable, reversible modifications")
    print()
    repo_link = link(GITHUB_REPO_URL, GITHUB_REPO, COLOR_CYAN, COLOR_UNDERLINE)
    attr_link = link("https://github.com/QNIX-Dev/eligibility-antigravity-patcher", "eligibility-antigravity-patcher", COLOR_CYAN, COLOR_UNDERLINE)
    hint("Repository & License:")
    print(f"   • GitHub:  {repo_link}")
    print(f"   • License: GPL-3.0 (Upstream: AvenCores / trustybird; Attribution: {attr_link} / MIT)")



def redraw_main_screen(main_js_path, manager_path="", agy_path="", vscode_path="", vscode_agy_path="", show_search_line=False):

    clear_screen()
    print_banner()
    print_target_info(main_js_path, manager_path, agy_path, vscode_path=vscode_path,
                      vscode_agy_path=vscode_agy_path, show_search_line=show_search_line)
    print()
    print_update_status_notice()


def set_vscode_path(new_path):
    """Колбэк для do_patch_vscode_flow — обновляет локальную переменную vscode_path
    в кадре run_cli (через sys._getframe)."""
    frame = sys._getframe(2)
    if frame.f_code.co_name == "run_cli":
        frame.f_locals["vscode_path"] = new_path


def set_vscode_agy_path(new_path):
    """Колбэк для do_patch_vscode_flow — обновляет локальную переменную vscode_agy_path
    в кадре run_cli (через sys._getframe)."""
    frame = sys._getframe(2)
    if frame.f_code.co_name == "run_cli":
        frame.f_locals["vscode_agy_path"] = new_path


def do_patch_vscode_flow(vscode_path, vscode_agy_path, set_js_cb=None, set_agy_cb=None):
    """Патчит расширение google.google-antigravity (extension.js) и бинарь
    ~/.gemini/bin/antigravity (agy) через agy-патчер.

    Патч блокируется, пока не найдены ОБА файла: extension.js и бинарь agy."""
    from patcher.agy.patcher import do_patch_agy

    # --- 0. Предварительный поиск: оба файла должны существовать ---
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
        missing.append("extension.js (VS Code extension 'google.google-antigravity')")
    if not vscode_agy_path or not os.path.isfile(vscode_agy_path):
        missing.append(f"agy binary ({describe_gemini_binary_path()})")

    if missing:
        err("Antigravity VS Code Patch blocked — required files not found:")
        for m in missing:
            err(f"  - {m}")
        hint("Install the 'Google Antigravity' extension in VS Code first")
        hint("(Extensions view -> search 'Antigravity' -> Install),")
        hint("run it once — it downloads the binary to ~/.gemini/bin automatically.")
        return False

    # --- 1. Патчим extension.js ---
    if not do_patch_vscode(vscode_path):
        return False

    # --- 2. Патчим бинарь ~/.gemini/bin/antigravity (или agy): auth + CLI гейты ---
    print()
    info(f"Found downloaded binary: {color(vscode_agy_path, COLOR_CYAN)}")
    from patcher.ide.backend import patch_backend_binary
    try:
        patch_backend_binary(vscode_agy_path)
        ok(f"Extension backend patched: {vscode_agy_path}")
    except LookupError:
        # Фолбэк для старых CLI-бинарей без встроенного MANAGER_GATE
        do_patch_agy(vscode_agy_path)
    except (OSError, ValueError) as e:
        err(f"Extension backend patch failed: {e}")
        return False
    return True


def run_cli():
    main_js_path = ""
    manager_path = ""
    agy_path = ""
    vscode_path = ""
    vscode_agy_path = ""
    searched = False

    # 1. Проверяем аргументы командной строки
    if len(sys.argv) > 1:
        args = [a for a in sys.argv[1:] if a not in ("--rollback", "-r")]
        if args:
            arg = " ".join(args)
            # Пытаемся определить тип цели
            ide_path = resolve_target_path(arg)
            if ide_path and os.path.isdir(ide_path):
                ide_path = find_main_js(ide_path)
            
            if ide_path and os.path.isfile(ide_path) and ide_path.endswith("main.js"):
                main_js_path = ide_path
            else:
                # Пробуем как Antigravity 2.0 (Manager / language_server)
                mgr_path = resolve_manager_path(arg)
                if mgr_path and os.path.isfile(mgr_path):
                    manager_path = mgr_path
                else:
                    # Пробуем как CLI (agy)
                    agy_p = resolve_agy_path(arg)
                    if agy_p and os.path.isfile(agy_p):
                        agy_path = agy_p
                    else:
                        err(f"Provided path does not exist or invalid: {arg}")

    # 2. Проверяем текущую директорию (для Antigravity IDE)
    if not main_js_path and not manager_path and not agy_path:
        local = os.path.join(os.getcwd(), "main.js")
        if os.path.exists(local):
            main_js_path = local
            info("Found main.js in current directory")

    # 3. Авто-поиск в системе
    if not main_js_path and not manager_path and not agy_path:
        info("Searching for installations...")
        searched = True

        ide_root = find_install_root()
        if ide_root:
            main_js_path = find_main_js(ide_root)

        manager_path = find_manager_binary()
        agy_path = find_agy_binary()

    # VS Code extension и его бинарь agy ищем всегда — независимо от того,
    # найдены ли остальные цели (это отдельный продукт со своей директорией).
    if not vscode_path or not vscode_agy_path:
        if not searched:
            info("Searching for installations...")
        if not vscode_path:
            vscode_path = find_extension_js()
        if not vscode_agy_path:
            vscode_agy_path = find_gemini_antigravity_binary()

    # Если ничего не нашли вообще, даем выбор между открытием страницы загрузки и вводом пути
    if not main_js_path and not manager_path and not agy_path:
        warn("No installations found automatically.")
        hint(f"Download URL: {color(DOWNLOAD_URL, COLOR_CYAN)}")
        print()
        print_menu_row("1", "Open download page in browser", DOWNLOAD_URL, COLOR_GREEN)
        print_menu_row("2", "Specify path to installed software", "manual path selection", COLOR_CYAN)
        print_menu_row("0", "Skip for now (go to main menu)", "", COLOR_YELLOW)
        print()

        act = input(color("  Select option > ", COLOR_CYAN, COLOR_BOLD)).strip()
        if act == "1":
            webbrowser.open(DOWNLOAD_URL)
            ok(f"Opening: {color(DOWNLOAD_URL, COLOR_CYAN)}")
            print()
        elif act == "2":
            print()
            hint("Please specify the path to Antigravity IDE, Antigravity 2.0, or agy.")
            print_path_examples()
            raw = input(color("\n  Path > ", COLOR_CYAN, COLOR_BOLD)).strip()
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
        print_menu_section("PATCH")
        print_menu_row("1", "Antigravity IDE patch", "bypass region lock (isGoogleInternal)", COLOR_GREEN)
        print_menu_row("2", "Antigravity 2.0 patch", "patch language_server binary", COLOR_GREEN)
        print_menu_row("3", "Antigravity CLI (agy) patch", "unlock agy tool", COLOR_GREEN)
        print_menu_row("4", "Antigravity VS Code Patch", "patch google.google-antigravity extension.js + agy binary", COLOR_GREEN)

        print_menu_section("RESTORE")
        print_menu_row("5", "Antigravity IDE", "from backup", COLOR_YELLOW)
        print_menu_row("6", "Antigravity 2.0", "from backup", COLOR_YELLOW)
        print_menu_row("7", "Antigravity CLI", "from backup", COLOR_YELLOW)
        print_menu_row("8", "Antigravity VS Code extension", "from backup", COLOR_YELLOW)

        print_menu_section("TOOLS")
        print_menu_row("9", "Check for updates", "check GitHub releases", COLOR_CYAN)
        print_menu_row("10", "Open GitHub repository", "source & updates", COLOR_CYAN)
        print_menu_row("11", "Select custom path", "override auto-detected target", COLOR_CYAN)
        print_menu_row("12", "About program", "information & author links", COLOR_CYAN)

        print()
        print_menu_row("0", "Exit", "quit the patcher", COLOR_RED)
        print_menu_footer("Tip: patches are reversible — use RESTORE any time.")

        choice = input(color("\n  Select option > ", COLOR_CYAN, COLOR_BOLD)).strip()
        print()

        if choice == "0":
            return

        # Пустой ввод — не выходим, просто перерисовываем меню
        if choice == "":
            redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                               vscode_agy_path, show_search_line=searched)
            continue

        valid_choices = {str(i) for i in range(1, 13)}
        if choice not in valid_choices:
            err("Invalid choice")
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
                new_p = offer_download_and_block("Antigravity 2.0", target_type="manager")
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
        elif choice == "5":
            if main_js_path:
                do_restore(main_js_path, show_search_line=searched)
            else:
                err("Antigravity IDE path is not set. Please select custom path (Option 11) first.")
        elif choice == "6":
            if manager_path:
                do_restore_manager(manager_path)
            else:
                err("Antigravity 2.0 (language_server) path is not set. Please select custom path (Option 11) first.")
        elif choice == "7":
            if agy_path:
                do_restore_agy(agy_path)
            else:
                err("Antigravity CLI path is not set. Please select custom path (Option 11) first.")
        elif choice == "8":
            if vscode_path:
                do_restore_vscode(vscode_path)
            else:
                err("Antigravity VS Code extension path is not set. Please select custom path (Option 11) first.")
        elif choice == "9":
            check_for_updates(silent=False)
        elif choice == "10":
            print_target_info(main_js_path, manager_path, agy_path, vscode_path=vscode_path,
                              vscode_agy_path=vscode_agy_path, show_search_line=searched)
            print()
            if confirmed("Open GitHub repository in browser?"):
                webbrowser.open(GITHUB_REPO_URL)
                ok(f"Opening: {color(GITHUB_REPO_URL, COLOR_CYAN)}")
            else:
                cancel("Cancelled.")
        elif choice == "11":
            while True:
                redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                                   vscode_agy_path, show_search_line=searched)
                print_menu_section("SELECT CUSTOM PATH")
                print_menu_row("1", "Antigravity IDE path", "folder or main.js", COLOR_GREEN)
                print_menu_row("2", "Antigravity 2.0 path", "folder or language_server binary", COLOR_GREEN)
                print_menu_row("3", "Antigravity CLI path", "agy.exe or folder", COLOR_GREEN)
                print_menu_row("4", "VS Code extension path (JS)", "extension.js or extensions folder", COLOR_GREEN)
                print_menu_row("5", "VS Code binary path (agy)", "agy/antigravity binary in ~/.gemini/bin", COLOR_GREEN)
                print()
                print_menu_row("0", "Back", "return to main menu", COLOR_RED)
                print_menu_footer("Leaves auto-detection results intact for other targets.")

                sub_choice = input(color("\n  Select option > ", COLOR_CYAN, COLOR_BOLD)).strip()
                if sub_choice == "0":
                    handled = False
                    break

                if sub_choice == "1":
                     print()
                     hint("Enter the path to Antigravity IDE folder or main.js file.")
                     print_path_examples()
                     raw = input(color("\n  IDE Path > ", COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_target_path(raw)
                         if new_path and os.path.exists(new_path):
                             if os.path.isdir(new_path):
                                 new_path = find_main_js(new_path)
                             if new_path and os.path.isfile(new_path):
                                 main_js_path = new_path
                                 searched = False
                                 ok("Antigravity IDE path updated!")
                             else:
                                 err("Could not resolve a valid Antigravity IDE target (main.js not found).")
                         else:
                             err("Path does not exist.")
                     print()
                     pause()
                elif sub_choice == "2":
                     print()
                     hint("Enter the path to Antigravity 2.0 app folder or language_server binary.")
                     print_path_examples()
                     raw = input(color("\n  Antigravity 2.0 Path > ", COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_manager_path(raw)
                         if new_path and os.path.isfile(new_path):
                             manager_path = new_path
                             searched = False
                             ok("Antigravity 2.0 path updated!")
                         else:
                             err("Could not resolve a valid Antigravity 2.0 target (language_server not found).")
                     print()
                     pause()
                elif sub_choice == "3":
                     print()
                     hint("Enter the path to the agy binary (agy.exe) or its folder.")
                     print_path_examples()
                     raw = input(color("\n  AGY Path > ", COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_agy_path(raw)
                         if new_path and os.path.isfile(new_path):
                             agy_path = new_path
                             searched = False
                             ok("Antigravity CLI path updated!")
                         else:
                             err("Could not resolve a valid Antigravity CLI target.")
                     print()
                     pause()
                elif sub_choice == "4":
                     print()
                     hint("Enter the path to extension.js, the google.google-antigravity-*")
                     hint("extension folder, or the .vscode/extensions root folder.")
                     raw = input(color("\n  VS Code Extension Path (JS) > ", COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_extension_path(raw)
                         if new_path and os.path.isfile(new_path):
                             vscode_path = new_path
                             searched = False
                             ok("Antigravity VS Code extension path updated!")
                         else:
                             err("Could not resolve a valid VS Code extension target (extension.js not found).")
                     print()
                     pause()
                elif sub_choice == "5":
                     print()
                     hint(f"Enter the path to the agy/antigravity binary downloaded")
                     hint(f"by the extension ({describe_gemini_binary_path()}) or any agy file.")
                     raw = input(color("\n  VS Code Binary Path (agy) > ", COLOR_CYAN, COLOR_BOLD)).strip()
                     if raw:
                         new_path = resolve_agy_path(raw)
                         if new_path and os.path.isfile(new_path):
                             vscode_agy_path = new_path
                             searched = False
                             ok("VS Code agy binary path updated!")
                         else:
                             err("Could not resolve a valid VS Code agy binary target.")
                     print()
                     pause()
            handled = True
        elif choice == "12":
            show_about()

        print()

        if handled:
            pause()
        redraw_main_screen(main_js_path, manager_path, agy_path, vscode_path,
                           vscode_agy_path, show_search_line=searched)
