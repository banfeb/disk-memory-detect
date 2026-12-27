"""Compare legacy-compatible trees. Every file contributes to its own parent once."""
from dataclasses import dataclass, field
from datetime import datetime
from heapq import nsmallest
import math
import os
import time

from dmd.scanner import check_cancel


def key(path):
    return os.path.normcase(os.path.abspath(path))


def unpack(tree):
    return next(iter(tree.items()))


def _seconds(value):
    try:
        value = float(value)
        if not math.isfinite(value) or value < 0:
            return None
        if value > 1e11:
            value /= 1000
        return value if value < 253402300800 else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def safe_time(value):
    timestamp = _seconds(value)
    try:
        return datetime.fromtimestamp(timestamp) if timestamp is not None else None
    except (OSError, ValueError, OverflowError):
        return None


@dataclass(slots=True)
class FileChange:
    path: str
    delta: int


@dataclass(slots=True)
class Row:
    path: str
    growth: int = 0
    release: int = 0
    files: list = field(default_factory=list)

    @property
    def net(self):
        return self.growth - self.release


@dataclass(slots=True)
class Move:
    old: str
    new: str
    size: int


@dataclass(slots=True)
class Analysis:
    growth: int = 0
    release: int = 0
    rows: list = field(default_factory=list)
    moves: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    skipped: int = 0
    current_errors: int = 0

    @property
    def net(self):
        return self.growth - self.release


def _largest(items, count, attr):
    return nsmallest(count, items, key=lambda item: (-getattr(item, attr), item.path))


def _children(node):
    return node["children"] if node and node["type"] == "folder" else ()


def analyze(old, new, *, topn=10, minsize=0, files=3, lookback_days=7,
            now=None, cancel=None, exclude=(), detect_moves=False):
    """Rank positive direct net deltas. No threshold is used to prune traversal."""
    if topn < 1 or minsize < 0 or files < 0 or lookback_days < 0:
        raise ValueError("topn 必须大于 0，minsize、files、lookback_days 不能为负")
    current = time.time() if now is None else now
    cutoff = current - lookback_days * 86400
    root, after = unpack(new)
    before = None
    if old is not None:
        old_root, before = unpack(old)
        if key(old_root) != key(root):
            raise ValueError("两次快照的扫描根目录不同")
    ignore = {key(p) for p in exclude}
    result = Analysis()
    # File IDs are optional. Only unmatched paths need to be kept for renames.
    pending = ({}, {})
    delayed = {}
    work = [(root, before, after)]
    checked = 0

    def add(row, path, delta):
        if delta > 0:
            row.growth += delta
            result.growth += delta
            if files:
                row.files.append(FileChange(path, delta))
                if len(row.files) >= 2 * files:
                    row.files = _largest(row.files, files, "delta")
        elif delta < 0:
            row.release -= delta
            result.release -= delta

    def finish(row):
        if row.net > 0 and row.net >= minsize:
            row.files = _largest(row.files, files, "delta")
            result.rows.append(row)
            if len(result.rows) >= 2 * topn:
                result.rows = _largest(result.rows, topn, "net")

    def unmatched(row, path, info, side):
        identity = info.get("file_id") if detect_moves else None
        if identity:
            # Windows file IDs can be reused after deletion.
            if os.name == "nt":
                identity = (identity, info.get("creation_time"))
            pending[side].setdefault(identity, []).append((row, path, info["size"]))
            delayed[id(row)] = row
        else:
            add(row, path, info["size"] if side else -info["size"])

    def visit(row, path, previous, present):
        nonlocal checked
        checked += 1
        if checked % 1024 == 0:
            check_cancel(cancel)
        if (previous and previous.get("error")) or (present and present.get("error")):
            result.skipped += 1
            if present and present.get("error"):
                result.current_errors += 1
            if result.skipped <= 3:
                result.warnings.append(f"无法可靠对比，已跳过 {path}")
            return
        was_dir = previous and previous["type"] == "folder"
        is_dir = present and present["type"] == "folder"
        if was_dir or is_dir:
            if ignore and key(path) in ignore:
                return
            work.append((path, previous if was_dir else None, present if is_dir else None))
        a = None if was_dir else previous
        b = None if is_dir else present
        if old is None:
            if b:
                created = _seconds(b.get("creation_time"))
                if created is not None and cutoff <= created <= current:
                    add(row, path, b["size"])
        elif a and b:
            if (detect_moves and a.get("file_id") and b.get("file_id")
                    and a["file_id"] != b["file_id"]):
                unmatched(row, path, a, 0)
                unmatched(row, path, b, 1)
            else:
                add(row, path, b["size"] - a["size"])
        elif a:
            unmatched(row, path, a, 0)
        elif b:
            unmatched(row, path, b, 1)

    while work:
        check_cancel(cancel)
        directory, a, b = work.pop()
        row = Row(directory)
        # One temporary index per directory. Basenames tolerate legacy root aliases.
        index = {}
        for child in _children(a):
            path, info = unpack(child)
            index[os.path.basename(path)] = (path, info)
            if len(index) % 1024 == 0:
                check_cancel(cancel)
        for child in _children(b):
            path, info = unpack(child)
            previous = index.pop(os.path.basename(path), None)
            visit(row, path, previous[1] if previous else None, info)
        for path, info in index.values():
            visit(row, path, info, None)
        if id(row) not in delayed:
            finish(row)

    for identity, removed in pending[0].items():
        check_cancel(cancel)
        created = pending[1].get(identity, ())
        if len(removed) == len(created) == 1:
            _, old_path, old_size = removed[0]
            row, new_path, new_size = created[0]
            result.moves.append(Move(old_path, new_path, new_size))
            add(row, new_path, new_size - old_size)
            del pending[1][identity]
        else:
            for row, path, size in removed:
                add(row, path, -size)
    for created in pending[1].values():
        for row, path, size in created:
            add(row, path, size)
    for row in delayed.values():
        finish(row)
    result.rows = _largest(result.rows, topn, "net")
    if result.skipped:
        result.warnings.append(f"共跳过 {result.skipped} 个不可比较的文件或目录，统计不完整")
    return result
