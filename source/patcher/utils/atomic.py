import os
import shutil
import stat
import tempfile
import time


def fsync_dir(dirpath):
    """Sync parent directory metadata on POSIX after atomic rename."""
    if os.name == "nt":
        return

    flags = os.O_RDONLY
    if hasattr(os, "O_DIRECTORY"):
        flags |= os.O_DIRECTORY

    fd = os.open(dirpath, flags)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _validate_regular_target(path):
    path = os.path.abspath(path)
    if os.path.islink(path):
        raise ValueError("Refusing to patch symlink")
    if not os.path.isfile(path):
        raise ValueError("Target is not a regular file")
    return path


def atomic_replace_posix(path, data, meta_source=None, preserve_times=False):
    """Atomically replace a file on POSIX via a sibling temporary file + os.replace."""
    path = _validate_regular_target(path)
    if meta_source is None:
        meta_source = path

    st = os.stat(meta_source)
    directory = os.path.dirname(path)

    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=directory,
    )

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

            try:
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
            except OSError:
                pass

            os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))

        if preserve_times:
            try:
                os.utime(tmp_path, ns=(st.st_atime_ns, st.st_mtime_ns))
            except OSError:
                pass

        os.replace(tmp_path, path)
        fsync_dir(directory)
        tmp_path = None
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def atomic_replace_windows(path, data, meta_source=None, preserve_times=False):
    """Atomically replace a file on Windows via a sibling temporary file + os.replace.

    Probes write-lock availability upfront so locked binaries fail fast before
    allocating temporary disk space, and keeps the original target intact if any
    write or rename step fails.
    """
    path = _validate_regular_target(path)

    # Fail fast if the target executable is currently locked by a running process.
    with open(path, "r+b"):
        pass

    directory = os.path.dirname(path)
    fd, tmp_path = tempfile.mkstemp(
        prefix=f".{os.path.basename(path)}.",
        suffix=".tmp",
        dir=directory,
    )

    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())

        if preserve_times and meta_source and os.path.exists(meta_source):
            try:
                shutil.copystat(meta_source, tmp_path)
            except OSError:
                pass
        else:
            try:
                shutil.copymode(meta_source or path, tmp_path)
            except OSError:
                pass

        last_err = None
        for attempt in range(3):
            try:
                os.replace(tmp_path, path)
                tmp_path = None
                break
            except PermissionError as e:
                last_err = e
                if attempt < 2:
                    time.sleep(0.15)
                else:
                    raise last_err
    finally:
        if tmp_path is not None:
            try:
                os.unlink(tmp_path)
            except OSError:
                pass


def atomic_replace(path, data, meta_source=None, preserve_times=False):
    """Cross-platform atomic file replacement."""
    if os.name == "nt":
        atomic_replace_windows(path, data, meta_source=meta_source, preserve_times=preserve_times)
    else:
        atomic_replace_posix(path, data, meta_source=meta_source, preserve_times=preserve_times)


def atomic_write_text(path, content, meta_source=None, preserve_times=False):
    """Atomically write UTF-8 text without translating line endings or truncating in place."""
    atomic_replace(
        path,
        content.encode("utf-8"),
        meta_source=meta_source,
        preserve_times=preserve_times,
    )


def validate_patch_params(bdata, patches):
    """Validate patch offsets and lengths before mutating bytearray data."""
    for off, g in patches:
        if off < 0:
            raise ValueError(f"Negative offset: {off}")

        fix = g.fix
        if hasattr(g, "orig"):
            orig = g.orig
            if len(fix) != len(orig):
                raise ValueError(
                    f"Patch changes file size: orig={len(orig)}, fix={len(fix)}"
                )
            if off + len(orig) > len(bdata):
                raise ValueError(
                    f"Patch offset out of bounds: offset={off}, "
                    f"patch_size={len(orig)}, file_size={len(bdata)}"
                )
            if bdata[off:off + len(orig)] != orig:
                raise ValueError(f"Original bytes mismatch at offset {off}")
        else:
            if off + len(fix) > len(bdata):
                raise ValueError(
                    f"Patch offset out of bounds: offset={off}, "
                    f"patch_size={len(fix)}, file_size={len(bdata)}"
                )


def apply_patches_to_data(bdata, patches):
    """Validate and apply (offset, gate) patches in-place on a bytearray."""
    validate_patch_params(bdata, patches)
    for off, g in patches:
        if hasattr(g, "orig"):
            bdata[off:off + len(g.orig)] = g.fix
        else:
            bdata[off:off + len(g.fix)] = g.fix
    return bdata
