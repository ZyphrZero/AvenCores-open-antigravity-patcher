import os
import re
import sys
import glob
import shutil
import struct
import json
from packaging.version import Version, InvalidVersion


def clean_path(raw_path):
    return raw_path.strip().strip('"').strip("'")


def _dedup_newest(paths):
    seen = set()
    out = []
    existing = {p for p in paths if p and os.path.isfile(p)}
    for p in sorted(existing, key=lambda x: os.path.getmtime(x), reverse=True):
        key = os.path.normcase(os.path.realpath(p))
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def _sort_versioned_server_bins(paths):
    """Sort ~/.antigravity-server/bin/<version>/language_server paths by semantic version then mtime."""
    seen = set()
    scored = []
    for p in paths:
        if not p or not os.path.isfile(p):
            continue
        key = os.path.normcase(os.path.realpath(p))
        if key in seen:
            continue
        seen.add(key)
        ver_str = _extract_version_from_server_path(p)
        try:
            ver_obj = Version(ver_str) if ver_str else Version("0")
        except InvalidVersion:
            ver_obj = Version("0")
        try:
            mtime = os.path.getmtime(p)
        except OSError:
            mtime = 0.0
        scored.append((ver_obj, mtime, p))
    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    return [item[2] for item in scored]


def _win_candidate_roots():
    out = []
    for var in ("LOCALAPPDATA", "PROGRAMFILES", "PROGRAMFILES(X86)", "ProgramData", "APPDATA"):
        p = os.environ.get(var)
        if not p:
            continue
        out.append(os.path.join(p, "Programs"))
        out.append(p)
    up = os.environ.get("USERPROFILE", "")
    if up:
        out.append(os.path.join(up, "scoop", "apps"))
    scoop = os.environ.get("SCOOP", "")
    if scoop:
        out.append(os.path.join(scoop, "apps"))

    try:
        import winreg
        hives = [(winreg.HKEY_CURRENT_USER, "HKCU"), (winreg.HKEY_LOCAL_MACHINE, "HKLM")]
        subkeys = [
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall",
            r"SOFTWARE\Wow6432Node\Microsoft\Windows\CurrentVersion\Uninstall",
        ]
        for hive, _ in hives:
            for subkey in subkeys:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        info_key = winreg.QueryInfoKey(key)
                        for i in range(info_key[0]):
                            try:
                                name = winreg.EnumKey(key, i)
                                with winreg.OpenKey(key, name) as sub:
                                    disp = ""
                                    try:
                                        disp, _ = winreg.QueryValueEx(sub, "DisplayName")
                                    except OSError:
                                        pass
                                    if disp and "antigravity" in disp.lower():
                                        try:
                                            loc, _ = winreg.QueryValueEx(sub, "InstallLocation")
                                            if loc:
                                                out.append(loc)
                                        except OSError:
                                            pass
                            except OSError:
                                pass
                except OSError:
                    pass
    except ImportError:
        pass

    return [p for p in out if p and os.path.isdir(p)]


def _posix_user_home():
    from patcher.utils.file import get_posix_invoking_user_home
    user_home = get_posix_invoking_user_home()
    return user_home if user_home else os.path.expanduser("~")


def _posix_candidate_roots():
    user_home = _posix_user_home()
    out = ["/opt", "/usr/share", "/usr/lib", "/usr/local/share", "/usr/local/lib"]
    if sys.platform == "darwin":
        out.append("/Applications")
        if user_home:
            out.append(os.path.join(user_home, "Applications"))
    if user_home:
        out.append(os.path.join(user_home, ".local/share"))
    return [p for p in out if p and os.path.isdir(p)]


def _antigravity_server_bins_under(root_dir):
    """Find Remote/WSL server binaries under <root>/.antigravity-server/bin/<ver>/language_server
    or directly when <root> is already .antigravity-server or .antigravity-server/bin."""
    if not root_dir or not os.path.isdir(root_dir):
        return []
    hits = []
    for bname in ("language_server", "language_server.exe"):
        for pat in (
            os.path.join(root_dir, ".antigravity-server", "bin", "*", bname),
            os.path.join(root_dir, "bin", "*", bname),
            os.path.join(root_dir, "*", bname),
        ):
            hits.extend(glob.glob(pat))
    return _sort_versioned_server_bins(hits)


def _looks_like_antigravity_ls(path):
    if not path or not os.path.isfile(path):
        return False
    low = path.lower()
    if "antigravity" in low or ".antigravity-server" in low:
        return True
    return bool(find_asar_relative_to_manager(path))


def find_manager_binary():
    """Locate the Antigravity APP language_server binary across desktop, WSL/Remote, and portable installs."""
    rel = os.path.join("resources", "bin", "language_server" + (".exe" if os.name == "nt" else ""))
    cands = []

    # 1. Standard installation directories
    if os.name == "nt":
        for root in _win_candidate_roots():
            cands += glob.glob(os.path.join(root, "*ntigravity*", rel))
            cands += glob.glob(os.path.join(root, "*ntigravity*", "*", rel))
            direct = os.path.join(root, rel)
            if os.path.isfile(direct):
                cands.append(direct)
    else:
        for root in _posix_candidate_roots():
            cands += glob.glob(os.path.join(root, "*ntigravity*", rel))
            cands += glob.glob(os.path.join(root, "*ntigravity*", "*", rel))
            if sys.platform == "darwin":
                cands += glob.glob(os.path.join(root, "*ntigravity*.app", "Contents", "Resources", "bin", "language_server"))
                cands += glob.glob(os.path.join(root, "*ntigravity*.app", "Contents", "resources", "bin", "language_server"))
            direct = os.path.join(root, rel)
            if os.path.isfile(direct):
                cands.append(direct)

    deduped = _dedup_newest(cands)
    if deduped:
        return deduped[0]

    # 2. WSL / Remote Linux server installations (~/.antigravity-server/bin/<version>/language_server)
    if os.name != "nt":
        remote_bins = _antigravity_server_bins_under(_posix_user_home())
        if remote_bins:
            return remote_bins[0]

    # 3. PATH lookup if it belongs to Antigravity APP (avoid hijacking unrelated LSP binaries)
    w = shutil.which("language_server")
    if w and _looks_like_antigravity_ls(w):
        return w

    # 4. Portable desktop installations
    try:
        from patcher.ide.discovery import find_portable_candidates
        for p_root in find_portable_candidates("antigravity"):
            p_bin = resolve_manager_path(p_root)
            if p_bin and os.path.isfile(p_bin):
                return p_bin
    except Exception:
        pass

    # 5. Last-resort PATH fallback
    if w and os.path.isfile(w):
        return w

    return ""


def resolve_manager_path(raw_path):
    if not raw_path:
        return ""
    cleaned = clean_path(raw_path)
    if not cleaned:
        return ""
    resolved = os.path.abspath(os.path.expandvars(os.path.expanduser(cleaned)))

    if os.path.isfile(resolved):
        return resolved

    if os.path.isdir(resolved):
        # Support both .exe and extensionless Linux binaries (e.g. \\wsl.localhost\... paths on Windows)
        names = ("language_server.exe", "language_server") if os.name == "nt" else ("language_server", "language_server.exe")
        for bin_name in names:
            p1 = os.path.join(resolved, "resources", "bin", bin_name)
            if os.path.isfile(p1):
                return p1
        if sys.platform == "darwin":
            for sub in ("Contents/Resources/bin/language_server", "Contents/resources/bin/language_server"):
                p2 = os.path.join(resolved, sub)
                if os.path.isfile(p2):
                    return p2
        for bin_name in names:
            p3 = os.path.join(resolved, bin_name)
            if os.path.isfile(p3):
                return p3
        # WSL / Remote ~/.antigravity-server directory structures
        remote_hits = _antigravity_server_bins_under(resolved)
        if remote_hits:
            return remote_hits[0]

    return ""


def _read_asar_header(f):
    try:
        f.seek(0)
        _, header_size, _, json_size = struct.unpack("<IIII", f.read(16))
        json_bytes = f.read(json_size)
        header = json.loads(json_bytes.decode("utf-8"))
        payload_offset = 8 + header_size
        return header, payload_offset
    except Exception:
        return None, None


def read_package_json_from_asar(asar_path):
    if not os.path.exists(asar_path):
        return None
    try:
        with open(asar_path, "rb") as f:
            header, payload_offset = _read_asar_header(f)
            if header is None:
                return None

            files = header.get("files", {})
            pkg_entry = files.get("package.json")
            if pkg_entry and "offset" in pkg_entry and "size" in pkg_entry:
                offset = int(pkg_entry["offset"])
                size = pkg_entry["size"]
                f.seek(payload_offset + offset)
                data = f.read(size)
                pkg_data = json.loads(data.decode("utf-8"))
                return pkg_data.get("version")
    except Exception:
        pass
    return None


def find_asar_relative_to_manager(manager_path):
    parent = os.path.dirname(manager_path)
    for _ in range(4):
        if not parent or parent == os.path.dirname(parent):
            break
        for sub in (
            "resources/app.asar",
            "resources/app1.asar",
            "app.asar",
            "app1.asar",
            "Contents/Resources/app.asar",
            "Contents/Resources/app1.asar",
            "Contents/resources/app.asar",
            "Contents/resources/app1.asar",
        ):
            p = os.path.join(parent, sub)
            if os.path.exists(p):
                return p
        parent = os.path.dirname(parent)
    return ""


_SERVER_VER_RE = re.compile(r"(?:^|[\\/])bin[\\/](\d+\.\d+\.\d+(?:[-+._a-zA-Z0-9]*)?)[\\/]language_server(?:\.exe)?$", re.I)


def _extract_version_from_server_path(manager_path):
    if not manager_path:
        return None
    m = _SERVER_VER_RE.search(manager_path)
    if not m:
        return None
    ver_str = m.group(1)
    try:
        Version(ver_str)
        return ver_str
    except InvalidVersion:
        return None


def get_antigravity_version(manager_path):
    asar_path = find_asar_relative_to_manager(manager_path)
    if asar_path:
        ver = read_package_json_from_asar(asar_path)
        if ver:
            return ver
    return _extract_version_from_server_path(manager_path)
