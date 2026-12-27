"""Compatibility wrapper for the original Python interface."""
from datetime import datetime
import os

from tabulate import tabulate

from dmd import algorithm
from dmd.analysis import analyze, safe_time, unpack
from dmd.scanner import scan_tree


def _targets(result):
    return [{row.path: row.net} for row in result.rows]


class DirectoryUsageTracker:
    def __init__(self, config):
        rc = config.RC
        self.dir_path = self.root_node = os.fsdecode(rc.dir_path)
        self.top_n = rc.top_n
        self.min_size = rc.min_size
        self.lookback_days = rc.lookback_days
        self.target_folders = []
        self.new_folders_tree = scan_tree(self.dir_path, exclude=(config.SC.dir_path,))

    def get_change_of_folders(self, old_folders_tree):
        self.target_folders = _targets(analyze(old_folders_tree, self.new_folders_tree,
                                                topn=self.top_n, minsize=self.min_size))
        return self.target_folders

    def get_add_of_folders(self):
        self.target_folders = self.get_top_n_recent_folders(
            self.root_node, self.new_folders_tree, self.top_n, self.min_size, self.lookback_days)
        return self.target_folders

    def __str__(self):
        data = [(p, f"{v:,}") for row in self.target_folders for p, v in row.items()]
        return tabulate(data, headers=["文件夹路径", "增加大小(byte)"], tablefmt="grid")

    @staticmethod
    def safe_fromtimestamp(ts):
        return safe_time(ts) or datetime.fromtimestamp(0)

    @staticmethod
    def get_top_n_recent_folders(root_node, tree_folder, top_n, min_size, lookback_days):
        return _targets(analyze(None, {root_node: tree_folder[root_node]}, topn=top_n,
                                minsize=min_size, lookback_days=lookback_days))

    @staticmethod
    def get_folders_tree(root_path, use_multiprocessing=True):
        return scan_tree(root_path)

    @staticmethod
    def get_folders_tree_size(tree_folders, use_multiprocessing=True):
        # New scans already include sizes. Fill missing sizes for old callers.
        path, node = unpack(tree_folders)
        if node.get("size") is None:
            if node["type"] == "file":
                try:
                    node["size"] = os.path.getsize(path)
                except OSError as exc:
                    node["size"] = 0
                    node["error"] = str(exc)
            else:
                node["size"] = sum(DirectoryUsageTracker.get_folders_tree_size(c, False)
                                   for c in node["children"])
        return node["size"]

    get_change_folders_tree = staticmethod(algorithm.get_change_tree_folder)
    get_top_n_memory_consuming_folders = staticmethod(algorithm.get_top_n_memory_consuming_folders)
