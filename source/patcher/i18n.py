"""Bilingual UI support (English / Simplified Chinese) with persistent user preference."""

import ctypes
import json
import locale
import os
import sys

from patcher.utils.file import fix_posix_permissions, get_posix_invoking_user_home

SUPPORTED_LANGS = ("en", "zh")
_CURRENT_LANG = "en"


def normalize_lang(value):
    """Normalize a language tag ('zh', 'zh-CN', 'zh_Hans', 'en', 'en-US') to 'en' or 'zh'."""
    if not value:
        return None
    low = str(value).strip().lower().replace("-", "_")
    if low in ("zh", "cn", "chs", "zh_cn", "zh_hans", "zh_tw", "zh_hk", "zh_sg") or low.startswith("zh_"):
        return "zh"
    if low in ("en", "eng", "en_us", "en_gb") or low.startswith("en_"):
        return "en"
    return None


def get_lang():
    """Return current UI language code ('en' or 'zh')."""
    return _CURRENT_LANG


def is_zh():
    """Return True when Simplified Chinese UI is active."""
    return _CURRENT_LANG == "zh"


def get_settings_path():
    """Return per-user settings.json path (resolving real user home even under sudo)."""
    override = os.environ.get("OPEN_AG_CONFIG_PATH")
    if override:
        return override

    if os.name == "nt":
        base = os.environ.get("APPDATA") or os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "OpenAGPatcher", "settings.json")

    home = get_posix_invoking_user_home() or os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Application Support", "OpenAGPatcher", "settings.json")

    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg and (os.geteuid() != 0 if hasattr(os, "geteuid") else True):
        cfg_root = xdg
    else:
        cfg_root = os.path.join(home, ".config")
    return os.path.join(cfg_root, "open-ag-patcher", "settings.json")


def load_saved_lang():
    """Read saved language code from user settings.json, or return None if unset/unreadable."""
    path = get_settings_path()
    if not path or not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict):
            return normalize_lang(data.get("lang"))
    except Exception:
        return None
    return None


def save_lang(lang):
    """Persist language preference to user settings.json (best-effort, never raises)."""
    norm = normalize_lang(lang)
    if norm not in SUPPORTED_LANGS:
        return False
    path = get_settings_path()
    if not path:
        return False
    try:
        parent = os.path.dirname(path)
        if parent:
            os.makedirs(parent, exist_ok=True)
            fix_posix_permissions(parent)
        payload = {}
        if os.path.isfile(path):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                if isinstance(existing, dict):
                    payload.update(existing)
            except Exception:
                pass
        payload["lang"] = norm
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
        fix_posix_permissions(path)
        return True
    except Exception:
        return False


def detect_system_lang():
    """Detect whether the host OS UI language is Chinese; defaults to 'en' otherwise."""
    if os.name == "nt":
        try:
            lang_id = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            # Primary language ID 0x04 = LANG_CHINESE
            if (lang_id & 0x3FF) == 0x04:
                return "zh"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANG"):
        norm = normalize_lang(os.environ.get(env_key, "").split(".")[0])
        if norm:
            return norm

    try:
        loc = locale.getlocale()[0]
        norm = normalize_lang(loc)
        if norm:
            return norm
    except Exception:
        pass

    return "en"


def set_lang(lang, persist=False):
    """Set active UI language ('en' or 'zh') and optionally save to user settings."""
    global _CURRENT_LANG
    norm = normalize_lang(lang)
    if norm in SUPPORTED_LANGS:
        _CURRENT_LANG = norm
        if persist:
            save_lang(norm)
    return _CURRENT_LANG


def toggle_lang(persist=True):
    """Switch between English ('en') and Simplified Chinese ('zh')."""
    nxt = "zh" if _CURRENT_LANG == "en" else "en"
    return set_lang(nxt, persist=persist)


def init_i18n(argv=None):
    """Initialize UI language from CLI flags -> OPEN_AG_LANG -> saved config -> OS locale.

    Returns cleaned argv list with language flags ('--lang <val>', '--lang=<val>',
    '--zh', '--en') stripped so downstream argument parsers see only target flags/paths.
    """
    args = list(sys.argv[1:] if argv is None else argv)
    cleaned = []
    cli_lang = None

    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--zh", "--cn"):
            cli_lang = "zh"
            i += 1
            continue
        if arg == "--en":
            cli_lang = "en"
            i += 1
            continue
        if arg == "--lang":
            if i + 1 < len(args):
                parsed = normalize_lang(args[i + 1])
                if parsed:
                    cli_lang = parsed
                    i += 2
                    continue
        elif arg.startswith("--lang="):
            parsed = normalize_lang(arg.split("=", 1)[1])
            if parsed:
                cli_lang = parsed
                i += 1
                continue
        cleaned.append(arg)
        i += 1

    if cli_lang:
        set_lang(cli_lang, persist=False)
        return cleaned

    env_lang = normalize_lang(os.environ.get("OPEN_AG_LANG"))
    if env_lang:
        set_lang(env_lang, persist=False)
        return cleaned

    saved = load_saved_lang()
    if saved:
        set_lang(saved, persist=False)
        return cleaned

    set_lang(detect_system_lang(), persist=False)
    return cleaned


def t(en, zh):
    """Return `zh` when Simplified Chinese UI is active, otherwise `en`."""
    return zh if _CURRENT_LANG == "zh" else en
