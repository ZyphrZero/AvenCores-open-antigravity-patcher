import json
import threading
import urllib.request
import urllib.error
import webbrowser

from patcher.constants import (
    VERSION,
    GITHUB_REPO,
    GITHUB_RELEASES_URL,
    GITHUB_ISSUES_URL,
    GITHUB_API_LATEST_URL,
    COLOR_CYAN,
    COLOR_GREEN,
    COLOR_YELLOW,
    COLOR_BOLD,
)
from patcher.i18n import t
from patcher.utils.console import color, info, ok, warn, hint

RELEASES_URL = GITHUB_RELEASES_URL
ISSUES_URL = GITHUB_ISSUES_URL
API_URL = GITHUB_API_LATEST_URL

LAST_UPDATE_RESULT = None
_UPDATE_THREAD = None


def get_last_update_result():
    return LAST_UPDATE_RESULT


def set_last_update_result(result):
    global LAST_UPDATE_RESULT
    LAST_UPDATE_RESULT = result


def print_update_status_notice():
    """Print update notice in the main menu when a newer release is available."""
    res = LAST_UPDATE_RESULT
    if isinstance(res, tuple) and res[0] == "update_available":
        _, tag, url = res
        info(t(
            f"New version available: {color(tag, COLOR_GREEN, COLOR_BOLD)} (current: {color(VERSION, COLOR_YELLOW)})",
            f"发现新版本: {color(tag, COLOR_GREEN, COLOR_BOLD)}（当前版本: {color(VERSION, COLOR_YELLOW)}）",
        ))
        hint(t(f"Download: {color(url, COLOR_CYAN)}", f"下载地址: {color(url, COLOR_CYAN)}"))
        print()
    elif res == "up_to_date":
        ok(t(f"Patcher is up to date (v{VERSION})", f"当前已是最新版本 (v{VERSION})"))
        print()


def _parse_version(v):
    """Parse a version string like '1.3.9' into a tuple of ints."""
    v = v.strip().lstrip("vV")
    parts = []
    for p in v.split("."):
        try:
            parts.append(int(p))
        except ValueError:
            break
    return tuple(parts)


def _fetch_latest_release(timeout=2.5):
    """Fetch latest release info from GitHub API.

    Returns (status, tag, html_url) where status is one of:
    'ok', 'no_release', 'rate_limited', 'network_error'.
    """
    req = urllib.request.Request(
        API_URL,
        headers={
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": f"OpenAGPatcher/{VERSION}",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            tag = data.get("tag_name", "")
            html_url = data.get("html_url", "")
            if not tag:
                return ("no_release", None, None)
            return ("ok", tag, html_url)
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return ("no_release", None, None)
        if e.code in (403, 429):
            return ("rate_limited", None, None)
        return ("network_error", None, None)
    except Exception:
        return ("network_error", None, None)


def check_for_updates(silent=True, timeout=2.5):
    """Check for updates. Returns True if an update is available."""
    global LAST_UPDATE_RESULT
    status, tag, url = _fetch_latest_release(timeout=timeout)

    if status == "no_release":
        if not silent:
            info(t(
                f"No published releases found on {color(GITHUB_REPO, COLOR_CYAN)} (current: v{VERSION}).",
                f"仓库 {color(GITHUB_REPO, COLOR_CYAN)} 暂无已发布的 Release（当前版本: v{VERSION}）。",
            ))
        return False

    if status == "rate_limited":
        if not silent:
            warn(t(
                "GitHub API rate limit reached — please try again later.",
                "GitHub API 请求频率受限，请稍后再试。",
            ))
        return False

    if status != "ok" or not tag:
        if not silent:
            warn(t(
                "Could not check for updates (network unreachable).",
                "无法检查更新（网络不可达）。",
            ))
            hint(t(f"Releases page: {color(RELEASES_URL, COLOR_CYAN)}", f"发布页面: {color(RELEASES_URL, COLOR_CYAN)}"))
        return False

    current = _parse_version(VERSION)
    latest = _parse_version(tag)

    if latest > current:
        LAST_UPDATE_RESULT = ("update_available", tag, url or RELEASES_URL)
        if not silent:
            info(t(
                f"New version available: {color(tag, COLOR_GREEN, COLOR_BOLD)} (current: {color(VERSION, COLOR_YELLOW)})",
                f"发现新版本: {color(tag, COLOR_GREEN, COLOR_BOLD)}（当前版本: {color(VERSION, COLOR_YELLOW)}）",
            ))
            hint(t(f"Download: {color(url or RELEASES_URL, COLOR_CYAN)}", f"下载地址: {color(url or RELEASES_URL, COLOR_CYAN)}"))
        return True

    LAST_UPDATE_RESULT = "up_to_date"
    if not silent:
        ok(t(f"Already up to date (v{VERSION})", f"当前已是最新版本 (v{VERSION})"))
    return False


def start_background_update_check(timeout=2.5):
    """Run silent startup update check on a daemon thread without blocking CLI startup."""
    global _UPDATE_THREAD
    if _UPDATE_THREAD is not None and _UPDATE_THREAD.is_alive():
        return
    t = threading.Thread(
        target=check_for_updates,
        kwargs={"silent": True, "timeout": timeout},
        daemon=True,
    )
    _UPDATE_THREAD = t
    t.start()


def open_releases_page():
    """Open the GitHub releases page in the default browser."""
    webbrowser.open(RELEASES_URL)
    ok(t(f"Opening: {color(RELEASES_URL, COLOR_CYAN)}", f"正在打开: {color(RELEASES_URL, COLOR_CYAN)}"))


def open_issues_page():
    """Open the GitHub issues page in the default browser."""
    webbrowser.open(ISSUES_URL)
    ok(t(f"Opening: {color(ISSUES_URL, COLOR_CYAN)}", f"正在打开: {color(ISSUES_URL, COLOR_CYAN)}"))


def handle_patch_failure():
    """Handle patch failure or signature not found."""
    from patcher.cli import confirmed

    print()
    info(t("Checking for patcher updates...", "正在检查补丁工具更新..."))
    has_update = check_for_updates(silent=True, timeout=3.0)

    if has_update and isinstance(LAST_UPDATE_RESULT, tuple) and LAST_UPDATE_RESULT[0] == "update_available":
        _, tag, url = LAST_UPDATE_RESULT
        info(t(
            f"An update for Open AG Patcher is available: {color(tag, COLOR_GREEN, COLOR_BOLD)} (current: {color(VERSION, COLOR_YELLOW)})",
            f"Open AG Patcher 有可用更新: {color(tag, COLOR_GREEN, COLOR_BOLD)}（当前版本: {color(VERSION, COLOR_YELLOW)}）",
        ))
        hint(t(f"Download: {color(url, COLOR_CYAN)}", f"下载地址: {color(url, COLOR_CYAN)}"))
        if confirmed(t(
            "A patcher update is available. Would you like to open the releases page to install it?",
            "检测到补丁工具新版本，是否在浏览器中打开下载页面？",
        )):
            webbrowser.open(url or RELEASES_URL)
            ok(t(f"Opening: {color(url or RELEASES_URL, COLOR_CYAN)}", f"正在打开: {color(url or RELEASES_URL, COLOR_CYAN)}"))
    else:
        if LAST_UPDATE_RESULT == "up_to_date":
            ok(t(
                f"You are using the latest version of Open AG Patcher (v{VERSION}).",
                f"当前使用的已是最新版 Open AG Patcher (v{VERSION})。",
            ))

        hint(t(f"Issue tracker: {color(ISSUES_URL, COLOR_CYAN)}", f"问题反馈: {color(ISSUES_URL, COLOR_CYAN)}"))
        if confirmed(t("Would you like to open GitHub to create an issue?", "是否打开 GitHub 提交 Issue 反馈？")):
            webbrowser.open(ISSUES_URL)
            ok(t(f"Opening: {color(ISSUES_URL, COLOR_CYAN)}", f"正在打开: {color(ISSUES_URL, COLOR_CYAN)}"))
