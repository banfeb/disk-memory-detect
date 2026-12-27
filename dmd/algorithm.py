"""Legacy change-tree APIs. Normal scans use dmd.analysis without a third tree."""
from heapq import nsmallest
import os

from dmd.analysis import unpack


def _children(node):
    children = {}
    if node:
        for child in node.get("children", ()):
            path, item = unpack(child)
            children[os.path.basename(path)] = (path, item)
    return children


def get_change_tree_folder(old_folder_tree, new_folder_tree, root_node):
    root = {}
    pending = [(root_node, old_folder_tree[root_node], new_folder_tree[root_node], root)]
    while pending:
        path, old, new, target = pending.pop()
        kind = (new or old)["type"]
        delta = (new["size"] if new else 0) - (old["size"] if old else 0)
        node = {"node_type": "+" if new else "-", "change_size": delta if new else -delta,
                "type": kind, "children": []}
        target[path] = node
        if kind != "folder" or not new:
            continue
        left = _children(old)
        pairs = []
        for name, (child_path, value) in _children(new).items():
            previous = left.get(name)
            if previous and previous[1]["type"] == value["type"]:
                left.pop(name)
                pairs.append((child_path, previous[1], value))
            else:
                pairs.append((child_path, None, value))
        pairs.extend((p, v, None) for p, v in left.values())
        for p, a, b in pairs:
            dest = {}
            node["children"].append(dest)
            pending.append((p, a, b, dest))
    return root


def get_top_n_memory_consuming_folders(root_node, tree_folder, top_n, min_size):
    def candidates():
        stack = [(root_node, tree_folder[root_node])]
        while stack:
            path, node = stack.pop()
            if node["type"] != "folder" or node["node_type"] == "-":
                continue
            direct = node["change_size"]
            for child in node["children"]:
                name, info = unpack(child)
                if info["type"] == "folder":
                    direct -= info["change_size"] * (-1 if info["node_type"] == "-" else 1)
                    stack.append((name, info))
            if direct > 0 and direct >= min_size:
                yield -direct, path
    return [{path: -size} for size, path in nsmallest(top_n, candidates())]


def dick_change_tracker(old_tree_folder, new_tree_folder):
    return get_change_tree_folder(old_tree_folder, new_tree_folder, next(iter(old_tree_folder)))
