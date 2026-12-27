"""Bounded, reproducible offline workload. Run from repository root with -m."""
import argparse
import gzip
import json
import os
from pathlib import Path
import statistics
import tempfile
import time
import tracemalloc

import psutil


def wide(count, size):
    root = "synthetic"
    return {root: {"size": count * size, "type": "folder", "creation_time": 1,
                   "children": [{os.path.join(root, f"file-{i}"):
                                 {"type": "file", "size": size, "creation_time": 1}}
                                for i in range(count)]}}


def run(legacy):
    if legacy:
        # Used to measure the original checkout before applying these changes.
        from dmd.directory_usage_tracker import DirectoryUsageTracker as Tracker

        def scan(root):
            tree = Tracker.get_folders_tree(root)
            Tracker.get_folders_tree_size(tree)
            return tree

        def diff(a, b):
            tree = Tracker.get_change_folders_tree(a, b, "synthetic")
            return Tracker.get_top_n_memory_consuming_folders("synthetic", tree, 5, 0)[0]["synthetic"]

        def save(path, tree):
            with gzip.open(path, "wb") as f:
                f.write(json.dumps(tree, ensure_ascii=False, indent=4).encode("utf-8"))
    else:
        from dmd.scanner import scan_tree as scan
        from dmd.analysis import analyze
        from dmd.file_manager.json_file_manager import write_tree as save

        def diff(a, b):
            return analyze(a, b, topn=5).rows[0].net

    with tempfile.TemporaryDirectory(prefix="dmd-bench-") as temp:
        root = Path(temp) / "root"
        sub = root / "sub"
        sub.mkdir(parents=True)
        for i in range(256):
            (sub / str(i)).write_bytes(b"x" * 32)
        t0 = time.perf_counter()
        tree = scan(str(root))
        elapsed = time.perf_counter() - t0
        assert tree[str(root)]["size"] == 256 * 32
        print(f"scan 256 files: {elapsed*1000:.2f} ms")
        for count in (1000, 4000):
            a, b = wide(count, 1), wide(count, 2)
            timings = []
            for _ in range(3):
                t0 = time.perf_counter()
                assert diff(a, b) == count
                timings.append(time.perf_counter() - t0)
            print(f"diff {count}: {statistics.median(timings)*1000:.2f} ms (median)")
        path = os.path.join(temp, "test.json.gz")
        tracemalloc.start()
        save(path, b)
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
        with gzip.open(path, "rt", encoding="utf-8") as f:
            assert json.load(f) == b
        print(f"save 4000: peak Python allocation {peak/1024:.1f} KiB, gzip {os.stat(path).st_size} B")
        mem = psutil.Process().memory_info()
        print(f"process RSS {mem.rss/1024/1024:.1f} MiB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--legacy", action="store_true", help="Run only on the original 0.1.0 source tree")
    run(parser.parse_args().legacy)
