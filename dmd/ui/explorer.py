"""On-demand navigation of the in-memory snapshot. Never follows filesystem paths."""
from heapq import nlargest
import tkinter as tk
from tkinter import ttk

from .charts import MUTED, PAPER, Treemap, amount, basename

ROW_LIMIT = 250
TILE_LIMIT = 48


def largest_children(node, cancelled=None):
    """Keep a bounded number of child references, even for very wide directories."""
    def entries():
        for i, item in enumerate(node.get("children", ())):
            if cancelled and i % 4096 == 0 and cancelled.is_set():
                return
            yield next(iter(item.items()))

    return nlargest(ROW_LIMIT, entries(), key=lambda item: item[1]["size"])


def table(parent, headings, tree=True, height=8):
    """Build a tree, using its first column for paths when tree is enabled."""
    frame = ttk.Frame(parent)
    columns = [name for name, _, _ in headings if name != "#0"]
    widget = ttk.Treeview(frame, columns=columns, height=height, selectmode="browse",
                          show="tree headings" if tree else "headings")
    for name, title, width in headings:
        anchor = "w" if name in ("#0", "date", "name") else "e"
        widget.heading(name, text=title, anchor=anchor)
        widget.column(name, width=width, minwidth=min(width, 90), anchor=anchor,
                      stretch=(name in ("#0", "date", "name")))
    scroll = ttk.Scrollbar(frame, command=widget.yview)
    horizontal = ttk.Scrollbar(frame, orient="horizontal", command=widget.xview)
    widget.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
    widget.grid(row=0, column=0, sticky="nsew")
    scroll.grid(row=0, column=1, sticky="ns")
    horizontal.grid(row=1, column=0, sticky="ew")
    frame.columnconfigure(0, weight=1)
    frame.rowconfigure(0, weight=1)
    frame.pack(expand=True, fill="both")
    return widget


class Explorer(ttk.PanedWindow):
    def __init__(self, parent, submit):
        super().__init__(parent, orient="horizontal")
        self.submit = submit
        self.nodes = {}
        self.loaded = set()
        left = ttk.Frame(self, padding=(0, 0, 8, 0))
        right = ttk.Frame(self, padding=(8, 0, 0, 0))
        self.add(left, weight=2)
        self.add(right, weight=3)
        self.tree = table(left, [("#0", "目录与文件", 180), ("size", "逻辑大小", 115)])
        self.tree.tag_configure("file", foreground=MUTED)
        self.tree.tag_configure("error", foreground="#AE412B")
        self.tree.bind("<<TreeviewOpen>>", self._open)
        self.tree.bind("<<TreeviewSelect>>", self._select)
        self.path = tk.StringVar(self)
        self.caption = tk.StringVar(self)
        self.map = Treemap(right, self.jump, self.caption)
        bar = ttk.Frame(right)
        bar.pack(fill="x", pady=(0, 6))
        ttk.Button(bar, text="上一级", command=self.up, width=7).pack(side="left")
        ttk.Entry(bar, textvariable=self.path, state="readonly").pack(
            side="left", fill="x", expand=True, padx=(6, 0))
        self.map.pack(expand=True, fill="both")
        tk.Label(right, bg=PAPER, fg=MUTED, textvariable=self.caption, anchor="w",
                 width=1).pack(fill="x", pady=(5, 0))

    def show(self, data):
        self.tree.delete(*self.tree.get_children())
        self.nodes.clear()
        self.loaded.clear()
        self.path.set("")
        self.map.set_tiles([], "")
        if data:
            path, node = next(iter(data.items()))
            key = self._add("", path, node)
            self.tree.item(key, open=True)
            self.jump(key)

    def _add(self, parent, path, node):
        folder = node["type"] == "folder"
        tag = "error" if node.get("error") else "folder" if folder else "file"
        key = self.tree.insert(parent, "end", text=basename(path),
                               values=(amount(node["size"]),), tags=tag)
        self.nodes[key] = (path, node)
        if folder and node.get("children"):
            self.tree.insert(key, "end", text="加载中…")
        return key

    def _load(self, key):
        if key in self.loaded:
            return
        node = self.nodes[key][1]

        def insert(items):
            if key not in self.nodes:
                return
            self.tree.delete(*self.tree.get_children(key))
            for path, child in items:
                self._add(key, path, child)
            self.loaded.add(key)
            if key in self.tree.selection():
                self._render(key)

        if len(node.get("children", ())) > 4096:
            self.submit("正在整理目录", lambda stop, progress: largest_children(node, stop), insert)
        else:
            insert(largest_children(node))

    def jump(self, key):
        if key in self.nodes:
            self.tree.focus(key)
            self.tree.selection_set(key)
            self.tree.see(key)

    def up(self):
        if self.tree.selection():
            self.jump(self.tree.parent(self.tree.selection()[0]))

    def _open(self, event):
        key = self.tree.focus()
        if key in self.nodes:
            self._load(key)

    def _select(self, event):
        selected = self.tree.selection()
        if selected and selected[0] in self.nodes:
            key = selected[0]
            if key in self.loaded:
                self._render(key)
            else:
                self.path.set(self.nodes[key][0])
                self.map.set_tiles([], "正在整理目录…")
                self._load(key)

    def _render(self, key):
        path, node = self.nodes[key]
        self.path.set(path)
        tiles = []
        for child in self.tree.get_children(key)[:TILE_LIMIT]:
            file, meta = self.nodes[child]
            if meta["size"] > 0:
                tiles.append((child, basename(file), meta["size"]))
        other = node["size"] - sum(t[2] for t in tiles)
        if other > 0:
            tiles.append((None, "其他" if node["type"] == "folder" else basename(path), other))
        count = len(node.get("children", ()))
        hint = "单击区块查看详情" if count else ""
        if count > ROW_LIMIT:
            hint = f"目录树仅列出最大的 {ROW_LIMIT} 项"
        if node.get("error"):
            hint = str(node["error"])
        self.map.set_tiles(tiles, f"{amount(node['size'])}    {count:,} 项    {hint}")
