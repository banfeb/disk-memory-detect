"""Shared application operations for the command line and desktop views."""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
import os

import psutil

from dmd.analysis import Analysis, analyze, key, unpack
from dmd.file_manager.json_file_manager import Snapshot, read_tree, save_snapshot, snapshots
from dmd.scanner import check_cancel, io_path, scan_tree


@dataclass(slots=True, kw_only=True)
class Report(Analysis):
    tree: dict
    snapshot: Snapshot
    previous: Snapshot | None
    mode: str = "full"

    @property
    def disk_delta(self):
        if self.previous and self.previous.used is not None and self.snapshot.used is not None:
            return self.snapshot.used - self.previous.used
        return None


def list_history(root, history_dir="./history", warnings=None):
    return snapshots(root, history_dir, warnings)


def load_tree(snapshot, cancel=None):
    return read_tree(snapshot.path, snapshot.root, cancel)


def _bound(items, value, upper):
    """Time bounds are inclusive. Dates without a time cover the entire day."""
    for item in items:
        if value in (item.path, os.path.basename(item.path)):
            return item.timestamp
    try:
        stamp = datetime.fromisoformat(value)
        if stamp.tzinfo is not None:
            stamp = stamp.astimezone().replace(tzinfo=None)
        if upper and len(value) == 10:
            stamp = datetime.combine(stamp.date(), time.max)
        return stamp
    except ValueError as exc:
        raise ValueError(f"找不到快照或日期格式有误 {value}") from exc


def select_history(items, start=None, end=None, days=None):
    if days is not None and (start or days <= 0):
        raise ValueError("--days 需为正数，且不能同时使用 --from")
    if end:
        upper = _bound(items, end, True)
        items = [x for x in items if x.timestamp <= upper]
    if start:
        lower = _bound(items, start, False)
        items = [x for x in items if x.timestamp >= lower]
    elif days is not None and items:
        try:
            lower = items[-1].timestamp - timedelta(days=days)
        except OverflowError as exc:
            raise ValueError("--days 超出有效日期范围") from exc
        items = [x for x in items if x.timestamp >= lower]
    return items


def _baseline(root, history_dir, cancel):
    warnings = []
    for snapshot in reversed(list_history(root, history_dir, warnings)):
        check_cancel(cancel)
        try:
            return snapshot, load_tree(snapshot, cancel), warnings
        except ValueError as exc:
            warnings.append(str(exc))
    return None, None, warnings


def _report(stats, previous, snapshot, tree, mode):
    if previous and previous.used is None:
        stats.warnings.append("旧快照可能包括联接点，或未标记无权限路径。升级后的首次对比仅供参考。")
    return Report(growth=stats.growth, release=stats.release, rows=stats.rows,
                  branches=stats.branches,
                  moves=stats.moves, warnings=stats.warnings, skipped=stats.skipped,
                  current_errors=stats.current_errors,
                  tree=tree, snapshot=snapshot, previous=previous, mode=mode)


def compare(old, new, *, topn=10, minsize=0, files=3, summary=False, cancel=None):
    """Compare two explicitly selected snapshots. Never access the scanned root."""
    if old.timestamp >= new.timestamp:
        raise ValueError("请选择时间先后不同的两个快照")
    if key(old.root) != key(new.root):
        raise ValueError("不能跨根目录比较快照")
    before, after = load_tree(old, cancel), load_tree(new, cancel)
    stats = analyze(before, after, topn=topn, minsize=minsize, files=files, cancel=cancel,
                    exclude=(os.path.dirname(old.path), os.path.dirname(new.path)),
                    detect_moves=old.identities and new.identities, summary=summary)
    if old.identities != new.identities:
        stats.warnings.append("仅一个快照包含文件标识，本次按路径对比")
    return _report(stats, old, new, after, "compare")


def _paths(root, history_dir):
    if not root or not history_dir:
        raise ValueError("扫描根目录和历史目录不能为空")
    root = os.path.abspath(root)
    if not os.path.isdir(io_path(root)):
        raise NotADirectoryError(f"扫描目录不存在或不可访问 {root}")
    history_dir = os.path.abspath(history_dir)
    if key(root) == key(history_dir):
        raise ValueError("历史目录和扫描根目录必须不同")
    if os.path.exists(history_dir) and not os.path.isdir(history_dir):
        raise ValueError(f"历史目录不是文件夹 {history_dir}")
    return root, history_dir


def _record(tree, previous, before, warnings, history_dir, mode, *,
            topn, minsize, files, lookback_days, cancel, identities, summary):
    root, _ = unpack(tree)
    usage = psutil.disk_usage(io_path(root))
    stats = analyze(before, tree, topn=topn, minsize=minsize, files=files, cancel=cancel,
                    lookback_days=lookback_days, exclude=(history_dir,), summary=summary,
                    detect_moves=bool(identities and previous and previous.identities))
    stats.warnings[:0] = warnings
    if previous and identities != previous.identities:
        stats.warnings.append("仅一个快照包含文件标识，本次按路径对比")
    check_cancel(cancel)
    current = save_snapshot(history_dir, tree, usage=usage, identities=identities,
                            incomplete=bool(stats.current_errors), cancel=cancel)
    return _report(stats, previous, current, tree, mode)


def scan(root, history_dir="./history", *, topn=10, minsize=0, lookback_days=7, files=3, summary=False,
         identities=False, cancel=None, progress=None):
    root, history_dir = _paths(root, history_dir)
    check_cancel(cancel)
    previous, before, warnings = _baseline(root, history_dir, cancel)
    tree = scan_tree(root, exclude=(history_dir,), cancel=cancel, progress=progress,
                     identities=identities)
    return _record(tree, previous, before, warnings, history_dir, "full", topn=topn,
                   minsize=minsize, files=files, lookback_days=lookback_days,
                   cancel=cancel, identities=identities, summary=summary)


def watch(root, history_dir="./history", *, topn=10, minsize=0, lookback_days=7, files=3, summary=False,
          identities=False, cancel=None, progress=None, interval=5.0, reconcile=3600.0):
    from dmd.incremental import watch_trees

    root, history_dir = _paths(root, history_dir)
    previous, before, warnings = _baseline(root, history_dir, cancel)
    stream = watch_trees(root, exclude=(history_dir,), cancel=cancel, progress=progress,
                         identities=identities, interval=interval, reconcile=reconcile)
    try:
        for tree, mode in stream:
            result = _record(tree, previous, before, warnings, history_dir, mode, topn=topn,
                             minsize=minsize, files=files, lookback_days=lookback_days,
                             cancel=cancel, identities=identities, summary=summary)
            previous, before, warnings = result.snapshot, tree, []
            yield result
    finally:
        stream.close()
