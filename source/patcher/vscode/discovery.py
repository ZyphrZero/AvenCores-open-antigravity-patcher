import os
import glob


def _user_home():
    """Return the target user's home directory. On POSIX under sudo, resolves the
    invoking user's home rather than /root so ~/.vscode-server and ~/.gemini are found."""
    if os.name == "posix":
        from patcher.utils.file import get_posix_invoking_user_home
        home = get_posix_invoking_user_home()
        if home:
            return home
    return os.path.expanduser("~")


def clean_path(raw_path):
    """Strip surrounding quotes and whitespace from a path string."""
    return raw_path.strip().strip('"').strip("'")


def _extension_roots():
    """Return existing VS Code extension root directories (Stable, Insiders, OSS, Remote Server),
    checking VSCODE_EXTENSIONS first when set."""
    home = _user_home()
    roots = []
    env = os.environ.get("VSCODE_EXTENSIONS")
    if env and os.path.isdir(env):
        roots.append(env)
    roots += [
        os.path.join(home, ".vscode", "extensions"),
        os.path.join(home, ".vscode-insiders", "extensions"),
        os.path.join(home, ".vscode-oss", "extensions"),
        os.path.join(home, ".vscode-server", "extensions"),
        os.path.join(home, ".vscode-server-insiders", "extensions"),
    ]
    seen = set()
    out = []
    for r in roots:
        key = os.path.normcase(os.path.abspath(r))
        if key not in seen and os.path.isdir(r):
            seen.add(key)
            out.append(r)
    return out


def find_extension_dir():
    """Return the newest google.google-antigravity-* extension directory by mtime, or ''."""
    candidates = []
    for root in _extension_roots():
        candidates += glob.glob(
            os.path.join(root, "google.google-antigravity-*")
        )
    dirs = [d for d in candidates if os.path.isdir(d)]
    if not dirs:
        return ""
    dirs.sort(key=lambda d: os.path.getmtime(d), reverse=True)
    return dirs[0]


def find_extension_js():
    """Return the path to extension.js for google.google-antigravity, or ''."""
    ext_dir = find_extension_dir()
    if not ext_dir:
        return ""
    js = os.path.join(ext_dir, "extension.js")
    return js if os.path.isfile(js) else ""


def resolve_extension_path(raw_path):
    """Resolve a user-supplied path to extension.js.
    Accepts extension.js directly, a google.google-antigravity-* folder, or an extensions root."""
    if not raw_path:
        return ""
    cleaned = clean_path(raw_path)
    if not cleaned:
        return ""
    resolved = os.path.abspath(os.path.expandvars(os.path.expanduser(cleaned)))

    if os.path.isfile(resolved):
        if os.path.basename(resolved).lower() == "extension.js":
            return resolved
        return resolved

    if os.path.isdir(resolved):
        direct = os.path.join(resolved, "extension.js")
        if os.path.isfile(direct):
            return direct
        hits = glob.glob(
            os.path.join(resolved, "google.google-antigravity-*", "extension.js")
        )
        hits = [h for h in hits if os.path.isfile(h)]
        if hits:
            hits.sort(key=lambda p: os.path.getmtime(p), reverse=True)
            return hits[0]

    return ""


def find_gemini_antigravity_binary():
    """Locate the backend binary downloaded to ~/.gemini/bin (agy[.exe] or antigravity[.exe]),
    returning the newest existing file by mtime or ''."""
    home = _user_home()
    ext = ".exe" if os.name == "nt" else ""
    found = []
    for name in ("agy", "antigravity"):
        p = os.path.join(home, ".gemini", "bin", name + ext)
        if os.path.isfile(p):
            found.append(p)
    if not found:
        return ""
    found.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return found[0]


def describe_gemini_binary_path():
    """Return a human-readable expected path for ~/.gemini/bin diagnostics."""
    name = "antigravity.exe" if os.name == "nt" else "antigravity"
    return os.path.join("~", ".gemini", "bin", name)
