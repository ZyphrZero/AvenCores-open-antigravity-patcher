import os
import hashlib
import time
import shutil
import subprocess

try:
    import pwd
except ImportError:
    pwd = None


def file_hash(path):
    """Return the SHA-256 hex digest of a file, or None on error."""
    try:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b""):
                h.update(chunk)
        return h.hexdigest()
    except Exception:
        return None


def file_size(path):
    try:
        return os.path.getsize(path)
    except Exception:
        return 0


def format_bytes(size_bytes):
    if size_bytes >= 1024 * 1024:
        return f"{size_bytes / 1024 / 1024:.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


def fix_posix_permissions(path):
    """Ensures the path and its contents are owned by the invoking user on POSIX when running via sudo."""
    if os.name != "posix" or os.getuid() != 0:
        return

    sudo_uid = os.environ.get("SUDO_UID")
    sudo_gid = os.environ.get("SUDO_GID")

    if sudo_uid and sudo_gid:
        try:
            subprocess.run(["chown", "-R", f"{sudo_uid}:{sudo_gid}", path], check=False, timeout=30)
        except Exception:
            pass


def get_posix_invoking_user_home():
    """Returns the invoking user's home on POSIX, even when running via sudo."""
    if os.name != "posix":
        return ""

    if pwd is not None:
        sudo_uid = os.environ.get("SUDO_UID")
        if sudo_uid:
            try:
                return pwd.getpwuid(int(sudo_uid)).pw_dir
            except Exception:
                pass

        sudo_user = os.environ.get("SUDO_USER")
        if sudo_user:
            try:
                return pwd.getpwnam(sudo_user).pw_dir
            except Exception:
                pass

    home = os.environ.get("HOME")
    if home:
        return home

    return os.path.expanduser("~")


def backup_json_file(path):
    if not os.path.exists(path):
        return ""

    base = f"{path}.bak-{time.strftime('%Y%m%d-%H%M%S')}"
    backup_path = base
    counter = 1
    while os.path.exists(backup_path):
        counter += 1
        backup_path = f"{base}-{counter}"

    shutil.copy2(path, backup_path)
    fix_posix_permissions(backup_path)
    return backup_path


def find_app_bundle(path):
    """Walk upward from path to locate the enclosing macOS .app bundle directory."""
    p = os.path.abspath(path)
    while p and p != os.path.dirname(p):
        if p.endswith(".app"):
            return p
        p = os.path.dirname(p)
    return ""


def remove_macos_immutable_flags(path):
    """Clear uchg/schg immutable flags on a macOS file or directory before writing.

    Files inside .app bundles may carry immutable flags that block writes even
    under root (Errno 1 Operation not permitted). Returns True on success or non-macOS.
    """
    import sys
    if sys.platform != "darwin":
        return True
    ok_flag = False
    # Use /usr/bin/chflags explicitly since PATH may be minimal in frozen builds.
    for args in (
        ["/usr/bin/chflags", "-R", "nouchg,noschg", path],
        ["/usr/bin/chflags", "-R", "nouchg", path],
        ["/usr/bin/chflags", "nouchg", path],
    ):
        try:
            res = subprocess.run(
                args,
                check=False, capture_output=True, timeout=30,
            )
            if res.returncode == 0:
                ok_flag = True
                break
        except FileNotFoundError:
            break
        except Exception:
            continue
    return ok_flag


def ensure_macos_writable(path):
    """Prepare a target inside a macOS .app bundle for backup or atomic replacement."""
    import sys
    if sys.platform != "darwin":
        return
    try:
        if os.path.isfile(path) or os.path.isdir(path):
            remove_macos_immutable_flags(path)
    except Exception:
        pass
    try:
        app_path = find_app_bundle(path)
        if app_path and os.path.normcase(app_path) != os.path.normcase(path):
            remove_macos_immutable_flags(app_path)
            remove_macos_quarantine(app_path)
    except Exception:
        pass


def remove_macos_quarantine(path):
    """Remove the com.apple.quarantine extended attribute via /usr/bin/xattr."""
    import sys
    if sys.platform != "darwin":
        return
    try:
        subprocess.run(
            ["/usr/bin/xattr", "-dr", "com.apple.quarantine", path],
            check=False, capture_output=True, timeout=30,
        )
    except FileNotFoundError:
        pass
    except Exception:
        pass


def resign_macos_bundle(main_js_path):
    """Apply an ad-hoc code signature to the enclosing .app bundle on macOS.

    Modifying any file inside a signed .app invalidates its signature and causes
    Hardened Runtime apps to fail on launch. Ad-hoc signing (`--sign -`) plus
    quarantine removal restores local launchability.
    """
    import sys
    if sys.platform != "darwin":
        return

    from patcher.i18n import t
    from patcher.utils.console import info, ok, warn

    app_path = find_app_bundle(main_js_path)
    if not app_path:
        # Target is outside an .app bundle (e.g. standalone/portable directory)
        return

    info(t(f"Re-signing {os.path.basename(app_path)} (ad-hoc)...", f"正在重签名 {os.path.basename(app_path)} (ad-hoc)..."))
    try:
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--deep", "--sign", "-", app_path],
            check=True, capture_output=True, text=True, timeout=60,
        )
        ok(t("Ad-hoc signature applied", "已应用 ad-hoc 重签名"))
    except FileNotFoundError:
        warn(t("codesign not found - install Xcode Command Line Tools", "未找到 codesign，请先安装 Xcode Command Line Tools"))
        return
    except subprocess.CalledProcessError as e:
        stderr = (e.stderr or "").strip()
        warn(t(f"codesign failed: {stderr}", f"codesign 签名失败: {stderr}"))
        return

    remove_macos_quarantine(app_path)


def resign_macos_binary(path):
    """Apply an ad-hoc code signature to a standalone Mach-O binary on macOS.

    Apple Silicon macOS immediately sends SIGKILL if a modified Mach-O binary's
    code signature no longer matches its contents.
    """
    import sys
    if sys.platform != "darwin":
        return

    from patcher.i18n import t
    from patcher.utils.console import info, ok, warn

    real = os.path.realpath(path)
    info(t(f"Re-signing {os.path.basename(real)} (ad-hoc)...", f"正在重签名 {os.path.basename(real)} (ad-hoc)..."))
    try:
        subprocess.run(
            ["/usr/bin/codesign", "--force", "--sign", "-", real],
            check=True, capture_output=True, text=True, timeout=60,
        )
        ok(t("Ad-hoc signature applied", "已应用 ad-hoc 重签名"))
    except FileNotFoundError:
        warn(t("codesign not found — install Xcode Command Line Tools", "未找到 codesign — 请先安装 Xcode Command Line Tools"))
    except subprocess.CalledProcessError as e:
        warn(t(f"codesign failed: {(e.stderr or '').strip()}", f"codesign 签名失败: {(e.stderr or '').strip()}"))
