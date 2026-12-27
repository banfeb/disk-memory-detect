"""Single-pass, cancellable directory scans using the original DMD tree shape."""

import errno
import os
import stat
import time


class ScanCancelled(Exception):
    """Raised before a cancelled scan can be used as a complete snapshot."""


def check_cancel(cancel):
    if cancel is not None and cancel.is_set():
        raise ScanCancelled("扫描已取消")


def io_path(path):
    """Use extended-length paths for Windows I/O only, never as snapshot keys."""
    path = os.fsdecode(path)
    if not path:
        raise FileNotFoundError(errno.ENOENT, "路径不能为空", path)
    if os.name != "nt":
        return path.rstrip("/") or "/"
    path = os.path.abspath(path)
    if path.startswith(("\\\\?\\", "\\\\.\\")):
        return path
    if path.startswith("\\\\"):
        return "\\\\?\\UNC\\" + path[2:]
    return "\\\\?\\" + path


def _is_link(info):
    if stat.S_ISLNK(info.st_mode):
        return True
    # Windows name-surrogate reparse points include junctions and mounted
    # volumes. Other tags (such as cloud metadata) do not imply a link.
    if getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        tag = getattr(info, "st_reparse_tag", 0)
        return not tag or bool(tag & 0x20000000)
    return False


def is_link_or_junction(path):
    """Inspect the final component without following it. Propagate I/O errors."""
    return _is_link(os.lstat(io_path(path)))


def _created(info):
    timestamp = getattr(info, "st_birthtime", None)
    if timestamp is None:
        timestamp = info.st_ctime
    try:
        timestamp = float(timestamp)
    except (ValueError, TypeError, OverflowError):
        return None
    # OS stat timestamps are in seconds. Exclude NaN, infinities and dates
    # outside the supported Unix epoch through year 9999.
    return timestamp if 0 <= timestamp < 253402300800 else None


def _file_node(info, identities):
    if not stat.S_ISREG(info.st_mode) or _is_link(info):
        return None
    node = {"type": "file", "size": info.st_size, "creation_time": _created(info)}
    # Multiple hard links share the same identity. A changed link name need
    # not represent a move of the underlying file.
    if identities and info.st_ino and info.st_nlink == 1:
        node["file_id"] = f"{info.st_dev}:{info.st_ino}"
    return node


def scan_file(path, *, identities=False):
    """Read one file for incremental updates. Links and special files are skipped."""
    return _file_node(os.lstat(io_path(path)), identities)


def _path_key(path):
    return os.path.normcase(os.path.abspath(io_path(path)))


def _error_text(exc):
    return f"{type(exc).__name__}: {exc.strerror or str(exc)}"


def scan_tree(root, *, exclude=(), cancel=None, progress=None, identities=False):
    """Return a snapshot of logical file sizes without following links.

    The root must be readable. Other failures leave an 'error' marker so that
    a partial scan cannot be mistaken for a deletion. Each directory is
    enumerated once, and its handle is closed before visiting descendants.
    """
    check_cancel(cancel)
    root = os.fsdecode(root)
    excluded = {}
    for item in exclude:
        key = _path_key(item)
        if key == _path_key(root):
            raise ValueError("扫描根目录不能同时作为排除目录")
        directory, name = os.path.split(key)
        excluded.setdefault(directory, set()).add(name)

    count = 0
    next_report = 0.0
    # A non-None final field is a postorder visit. Only references to existing
    # nodes are retained, with no second tree or open handle per stack level.
    stack = [(root, None, None)]
    while stack:
        check_cancel(cancel)
        path, parent, finished = stack.pop()
        if finished is not None:
            parent["size"] += finished["size"]
            continue

        folder = {"type": "folder", "size": 0, "creation_time": None, "children": []}
        try:
            native = io_path(path)
            # Check again at descent time, even if the entry was a directory
            # when its parent was enumerated.
            info = os.lstat(native)
            if _is_link(info):
                if parent is None:
                    raise OSError(errno.ELOOP, "不扫描符号链接或目录联接", path)
                continue
            if not stat.S_ISDIR(info.st_mode):
                raise NotADirectoryError(errno.ENOTDIR, "路径不是目录", path)
            folder["creation_time"] = _created(info)
        except OSError as exc:
            if parent is None:
                raise
            folder["error"] = _error_text(exc)

        if parent is None:
            tree = {root: folder}
        else:
            parent["children"].append({path: folder})
            if "error" in folder:
                continue
            stack.append((path, parent, folder))

        skip = excluded.get(_path_key(path)) if excluded else None
        prefix = os.path.join(path, "")
        try:
            with os.scandir(native) as entries:
                for entry in entries:
                    if cancel is not None:
                        check_cancel(cancel)
                    count += 1
                    if progress is not None and time.monotonic() >= next_report:
                        progress(count, path)
                        next_report = time.monotonic() + 0.1
                    if skip and os.path.normcase(entry.name) in skip:
                        continue
                    child = prefix + entry.name
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append((child, folder, None))
                            continue
                        # Windows DirEntry metadata contains no stable inode.
                        # Only request an additional lookup when IDs are wanted.
                        if identities and os.name == "nt":
                            info = os.lstat(entry.path)
                        else:
                            info = entry.stat(follow_symlinks=False)
                        node = _file_node(info, identities)
                    except OSError as exc:
                        node = {"type": "file", "size": 0, "creation_time": None,
                                "error": _error_text(exc)}
                    if node is not None:
                        folder["children"].append({child: node})
                        folder["size"] += node["size"]
        except OSError as exc:
            if parent is None:
                raise
            folder["error"] = _error_text(exc)

    check_cancel(cancel)
    if progress is not None:
        progress(count, root)
        check_cancel(cancel)
    return tree
