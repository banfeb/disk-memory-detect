"""Incremental snapshots. Only edited branches are copied between updates."""

import logging
import math
import os
import stat
import time
from dataclasses import dataclass, field
from threading import Event

from dmd.scanner import (
    ScanCancelled, check_cancel, io_path, is_link_or_junction, scan_file, scan_tree,
)

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class _Change:
    name: str = ""
    replace: bool = False
    children: dict = field(default_factory=dict)


def _batch(root, events, exclude):
    """Merge notifications into a trie. Never trust a path from a device."""
    ignored = {os.path.normcase(os.path.abspath(io_path(p))) for p in exclude}
    result = _Change()
    for action, relative in events:
        parts = relative.split(os.sep)
        if any(name in ("", ".", "..") or ":" in name or "/" in name or "\0" in name
               for name in parts):
            raise OSError("监听返回了无效的相对路径")
        path = os.path.normcase(os.path.abspath(io_path(os.path.join(root, relative))))
        if any(path == key or path.startswith(key + os.sep) for key in ignored):
            continue
        branch = result
        for name in parts:
            branch = branch.children.setdefault(os.path.normcase(name), _Change(name))
            branch.name = name
        # For writes, the parent directory may also get a modification notice.
        # Never recursively refresh that whole parent just because its mtime changed.
        if action != 3:  # FILE_ACTION_MODIFIED
            branch.replace = True
    return result


def _refresh(tree, changes, options):
    """Copy changed ancestors, retaining all unaffected child objects by reference."""
    root, node = next(iter(tree.items()))
    if is_link_or_junction(root):
        raise OSError("监听根目录变成了符号链接或目录联接")
    copied = dict(node)
    # Finalize a parent only after its changed descendants have been refreshed.
    stack = [(root, copied, changes)]
    while stack:
        check_cancel(options["cancel"])
        path, folder, change = stack.pop()
        if change is None:
            folder["size"] = sum(next(iter(c.values()))["size"] for c in folder["children"])
            continue
        stack.append((path, folder, None))
        children = []
        affected = {}
        for child in folder["children"]:
            previous, info = next(iter(child.items()))
            key = os.path.normcase(os.path.basename(previous))
            if key in change.children:
                affected[key] = (previous, info)
            else:
                children.append(child)
        folder["children"] = children
        for key, branch in change.children.items():
            check_cancel(options["cancel"])
            current = os.path.join(path, branch.name)
            previous, old = affected.get(key, (None, None))
            try:
                # Check every path component before descending, including ancestors
                # that existed in the baseline but were since replaced by links.
                if is_link_or_junction(current):
                    continue
                if not stat.S_ISDIR(os.lstat(io_path(current)).st_mode):
                    new = scan_file(current, identities=options["identities"])
                    if new is not None:
                        children.append({current: new})
                elif (branch.replace or old is None or current != previous or old.get("error")
                      or old["type"] != "folder"):
                    children.append(scan_tree(current, **options))
                elif not branch.children:
                    children.append({current: old})
                else:
                    new = dict(old)
                    children.append({current: new})
                    stack.append((current, new, branch))
            except (FileNotFoundError, NotADirectoryError):
                # A removed path (including the old end of a rename) is dropped.
                continue
    return {root: copied}


def _same_tree(before, after, cancel):
    """Ignore enumeration order, short-circuit on shared nodes and changed sizes."""
    stack = [(next(iter(before.values())), next(iter(after.values())))]
    while stack:
        check_cancel(cancel)
        old, new = stack.pop()
        if old is new:
            continue
        if any(old.get(k) != new.get(k)
               for k in ("type", "size", "creation_time", "error", "file_id")):
            return False
        left, right = old.get("children", ()), new.get("children", ())
        if len(left) != len(right):
            return False
        if left:
            lookup = {name: info for child in left for name, info in child.items()}
            for child in right:
                name, info = next(iter(child.items()))
                if name not in lookup:
                    return False
                if lookup[name] is not info:
                    stack.append((lookup[name], info))
    return True


def _open_reader(root):
    if os.name == "nt":
        from dmd.watch_windows import DirectoryNotifications
        try:
            if not is_link_or_junction(root):
                return DirectoryNotifications(io_path(root))
        except OSError as exc:
            logger.warning("Windows 目录通知不可用，改用完整扫描轮询 (%s)", exc)
    else:
        logger.warning("当前系统未提供 Windows 目录通知，改用完整扫描轮询")
    return None


def _collect(reader, cancel, interval, deadline):
    """Batch writes for one interval, bounding memory and cancellation latency."""
    events = {}
    end = deadline
    while True:
        check_cancel(cancel)
        remaining = end - time.monotonic()
        if remaining <= 0:
            if end == deadline:
                return None
            return events.values()
        notices = reader.poll(min(remaining, 0.2))
        if notices is None:
            logger.warning("目录通知不完整，重新扫描指定目录")
            return None
        if notices and not events:
            end = min(deadline, time.monotonic() + interval)
        for action, name in notices:
            key = os.path.normcase(name)
            if action != 3 or key not in events:
                events[key] = (action, name)
        if len(events) > 8192:
            logger.warning("积压路径过多，重新扫描指定目录")
            return None


def watch_trees(root, *, exclude=(), cancel=None, progress=None, identities=False,
                interval=5.0, reconcile=3600.0):
    """Yield (snapshot, 'full' or 'incremental'). Treat yielded trees as read-only.

    Each new session starts with a fresh scan. The listener runs before the scan
    so notifications are queued even while a baseline is being built or saved.
    """
    if not all(math.isfinite(n) and n > 0 for n in (interval, reconcile)):
        raise ValueError("interval 和 reconcile 必须为正的有限秒数")
    root = os.fsdecode(root)
    cancel = cancel if cancel is not None else Event()
    options = dict(exclude=tuple(exclude), cancel=cancel, progress=progress, identities=identities)
    reader = None
    try:
        check_cancel(cancel)
        reader = _open_reader(root)
        tree = scan_tree(root, **options)
        deadline = time.monotonic() + reconcile
        yield tree, "full"
        while not cancel.is_set():
            updated = None
            if reader is None:
                if cancel.wait(interval):
                    return
            else:
                try:
                    events = _collect(reader, cancel, interval, deadline)
                except OSError as exc:
                    logger.warning("收到异常目录通知，改用完整扫描轮询 (%s)", exc)
                    reader.close()
                    reader = None
                    events = None
                if events is not None:
                    try:
                        changes = _batch(root, events, options["exclude"])
                        if not changes.children:
                            continue
                        updated = _refresh(tree, changes, options)
                    except OSError as exc:
                        logger.warning("增量刷新失败，重新扫描指定目录 (%s)", exc)
            if updated is None:
                if reader is not None:
                    # Re-open the pathname in case its original handle became stale.
                    reader.close()
                    reader = _open_reader(root)
                updated = scan_tree(root, **options)
                deadline = time.monotonic() + reconcile
                mode = "full"
            else:
                mode = "incremental"
            check_cancel(cancel)
            if not _same_tree(tree, updated, cancel):
                tree = updated
                yield tree, mode
            elif mode == "full":
                tree = updated
    except ScanCancelled:
        return
    finally:
        if reader is not None:
            reader.close()
