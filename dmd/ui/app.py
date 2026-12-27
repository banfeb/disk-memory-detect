"""Small desktop client for the same snapshot service as the CLI."""
import os
from queue import Empty, SimpleQueue
from threading import Event, Thread
from time import monotonic
import tkinter as tk
from tkinter import filedialog, font, messagebox, ttk

from .charts import INK, LINE, MUTED, PAPER, TEAL, Trend, amount
from .explorer import Explorer, table


def _worker(job, stop, queue):
    """Keep all Tk calls on the UI thread, including progress and completion."""
    updated = 0

    def progress(entries, path):
        nonlocal updated
        now = monotonic()
        if now - updated >= 0.1:
            queue.put(("progress", f"已检查 {entries:,} 项    {path}"))
            updated = now

    try:
        result = job(stop, progress)
    except Exception as exc:
        if stop.is_set():
            queue.put(("cancelled", None))
        else:
            queue.put(("error", str(exc) or type(exc).__name__))
    else:
        queue.put(("success", result))


def _configure(window):
    default = font.nametofont("TkDefaultFont", root=window)
    if window.tk.call("tk", "windowingsystem") == "win32":
        default.configure(family="Microsoft YaHei UI", size=10)
    window.option_add("*Font", default)
    style = ttk.Style(window)
    style.theme_use("clam")
    style.configure(".", background=PAPER, foreground=INK, font=default, bordercolor=LINE)
    style.configure("TButton", padding=(9, 5), relief="flat", background="#E5EEF5")
    style.map("TButton", background=[("active", "#D1E4ED")])
    style.configure("Primary.TButton", background=TEAL, foreground=PAPER)
    style.map("Primary.TButton", background=[("active", "#086D69")])
    style.configure("TEntry", padding=5)
    style.configure("TCombobox", padding=4)
    style.configure("TNotebook", borderwidth=0, background=PAPER)
    style.configure("TNotebook.Tab", background=PAPER, padding=(20, 9))
    style.map("TNotebook.Tab", background=[("selected", "#D7F1EF")],
              padding=[("selected", (20, 9))],
              foreground=[("selected", TEAL)])
    style.configure("Treeview", rowheight=default.metrics("linespace") + 12,
                    fieldbackground=PAPER, background=PAPER)
    style.map("Treeview", background=[("selected", "#CDEBE8")], foreground=[("selected", INK)])
    style.configure("Treeview.Heading", background="#ECF3F8", padding=(4, 5))
    style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor=LINE,
                    borderwidth=0, lightcolor=TEAL, darkcolor=TEAL)


class DiskApp:
    def __init__(self, window, service, root=None, history_dir="./history"):
        self.window = window
        self.service = service
        self.history_dir = history_dir
        self.history = []
        self.closing = False
        self.stop = None
        self.paths = {}
        self.warnings = []
        self.path = tk.StringVar(window, value=os.fspath(root) if root else "")
        self.status = tk.StringVar(window, value="选择目录后点击开始扫描。只会扫描所选目录。")
        self.note = tk.StringVar(window)
        window.title("DMD  ·  磁盘空间分析")
        window.geometry(f"{min(window.winfo_screenwidth()-40, 1130)}x"
                        f"{min(window.winfo_screenheight()-90, 775)}")
        window.minsize(860, 580)
        window.configure(bg=PAPER)
        _configure(window)
        self._header()
        self._summary()
        self._footer()
        self.tabs = ttk.Notebook(window)
        self.tabs.pack(fill="both", expand=True, padx=20, pady=(6, 0))
        self.ranking = ttk.Frame(self.tabs, padding=(0, 9))
        self._build_ranking()
        self.explorer = Explorer(self.tabs, self.submit)
        self.timeline = ttk.Frame(self.tabs, padding=(0, 9))
        self._build_timeline()
        for page, title in ((self.ranking, "增长排行"), (self.explorer, "占用分布"),
                            (self.timeline, "历史趋势")):
            self.tabs.add(page, text=title)
        self._clear()
        self._history([])
        self.tabs.bind("<<NotebookTabChanged>>", self._tab_changed)
        window.protocol("WM_DELETE_WINDOW", self.close)
        window.bind("<Escape>", self.cancel)
        window.bind("<Control-o>", self.browse)
        self.entry.bind("<Return>", self.refresh)
        self.entry.focus_set()
        if root:
            self.refresh()

    def _header(self):
        bar = tk.Frame(self.window, bg=INK, padx=20, pady=16)
        bar.pack(fill="x")
        tk.Label(bar, text="DMD", font=("Segoe UI", 17, "bold"), fg="#66DED2",
                 bg=INK).pack(side="left", padx=(0, 16))
        tk.Label(bar, text="目标目录", fg=PAPER, bg=INK).pack(side="left", padx=(0, 8))
        self.action = ttk.Button(bar, text="开始扫描", style="Primary.TButton",
                                 command=self.scan, width=10)
        self.action.pack(side="right", padx=(10, 0))
        self.refresh_button = ttk.Button(bar, text="读取历史", command=self.refresh)
        self.refresh_button.pack(side="right", padx=(8, 0))
        self.browse_button = ttk.Button(bar, text="选择目录", command=self.browse)
        self.browse_button.pack(side="right", padx=(8, 0))
        self.entry = ttk.Entry(bar, textvariable=self.path)
        self.entry.pack(side="left", fill="x", expand=True)

    def _summary(self):
        frame = ttk.Frame(self.window, padding=(20, 12, 20, 6))
        frame.pack(fill="x")
        self.metrics = []
        self.headings = []
        for index, color in enumerate((INK, "#AF5023", TEAL, INK)):
            frame.columnconfigure(index, weight=1, uniform="metrics")
            heading = ttk.Label(frame, foreground=MUTED)
            heading.grid(row=0, column=index, sticky="w")
            number = ttk.Label(frame, font=("Segoe UI", 16, "bold"), foreground=color)
            number.grid(row=1, column=index, sticky="w")
            self.headings.append(heading)
            self.metrics.append(number)
        self.volume = ttk.Label(frame, foreground=MUTED)
        self.volume.grid(row=2, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.usage = ttk.Progressbar(frame)
        self.usage.grid(row=2, column=3, sticky="ew", pady=(6, 0))

    def _footer(self):
        frame = ttk.Frame(self.window, padding=(20, 8, 20, 12))
        frame.pack(fill="x", side="bottom")
        self.details = ttk.Button(frame, text="查看提示", command=self._details)
        self.identities = tk.BooleanVar(self.window, value=False)
        self.track_moves = ttk.Checkbutton(frame, text="识别移动（两次扫描均需启用）",
                                           variable=self.identities)
        self.track_moves.pack(side="right", padx=(8, 0))
        self.busy = ttk.Progressbar(frame, mode="indeterminate", length=108)
        self.message = ttk.Label(frame, textvariable=self.status, foreground=MUTED, width=1)
        self.message.pack(side="left", fill="x", expand=True)

    def _build_ranking(self):
        ttk.Label(self.ranking, textvariable=self.note, foreground=MUTED,
                  width=1).pack(fill="x", pady=(2, 8))
        self.selection = tk.StringVar(self.window)
        selected = ttk.Frame(self.ranking)
        selected.pack(side="bottom", fill="x", pady=(6, 0))
        ttk.Label(selected, text="选中路径", foreground=MUTED).pack(side="left", padx=(0, 9))
        ttk.Entry(selected, textvariable=self.selection, state="readonly").pack(
            side="left", fill="x", expand=True)
        self.rows = table(self.ranking, [("#0", "目录 / 主要增长文件", 405),
                          ("growth", "增长", 130), ("release", "释放", 130),
                          ("net", "净增长", 130)])
        self.rows.tag_configure("file", foreground=MUTED)
        self.rows.bind("<<TreeviewSelect>>", self._select_row)
        self.empty = ttk.Frame(self.rows, padding=18)
        self.empty_title = ttk.Label(self.empty, font=("Microsoft YaHei UI", 14, "bold"),
                                     foreground=TEAL)
        self.empty_title.pack()
        self.empty_text = ttk.Label(self.empty, foreground=MUTED)
        self.empty_text.pack(pady=(6, 0))

    def _build_timeline(self):
        bar = ttk.Frame(self.timeline)
        bar.pack(fill="x")
        self.old = ttk.Combobox(bar, state="readonly", width=23)
        self.new = ttk.Combobox(bar, state="readonly", width=23)
        for caption, box in (("从", self.old), ("到", self.new)):
            ttk.Label(bar, text=caption).pack(side="left", padx=(0, 7))
            box.pack(side="left", padx=(0, 12))
        self.compare_button = ttk.Button(bar, text="对比快照", command=self.compare)
        self.compare_button.pack(side="left")
        self.open_button = ttk.Button(bar, text="查看选中快照", command=self.open_snapshot)
        self.open_button.pack(side="right")
        ttk.Label(self.timeline, text="目录逻辑大小  ·  按快照先后排列，点击折线可定位快照",
                  foreground=MUTED).pack(anchor="w", pady=(8, 0))
        self.trend = Trend(self.timeline, self._pick_history)
        self.trend.pack(fill="x")
        self.timeline.bind("<Configure>", lambda e: self.trend.configure(
            height=max(72, min(220, int(e.height * .32)))))
        self.archive = table(self.timeline, [("date", "扫描时间", 235), ("size", "目录占用", 155),
                             ("used", "整卷已用", 155), ("free", "整卷可用", 155)], False, height=3)
        self.archive.bind("<<TreeviewSelect>>", self._highlight)
        self.archive.bind("<Double-1>", self.open_snapshot)
        self.archive.bind("<Return>", self.open_snapshot)

    def _say(self, text, error=False):
        self.status.set(text)
        self.message.configure(foreground="#B33924" if error else MUTED)

    def _tab_changed(self, event):
        if not self.stop and self.history:
            self._say(f"{self.history[-1].root}    共 {len(self.history)} 份快照")

    def _details(self):
        lines = self.warnings[:20]
        if len(self.warnings) > len(lines):
            lines.append(f"另有 {len(self.warnings) - len(lines)} 条提示")
        messagebox.showinfo("DMD 提示", "\n".join(lines), parent=self.window)

    def _lock(self, busy):
        for widget in (self.entry, self.browse_button, self.refresh_button, self.open_button,
                       self.compare_button, self.old, self.new, self.track_moves):
            widget.state(["disabled" if busy else "!disabled"])
        if busy:
            self.busy.pack(side="right", padx=(8, 0))
            self.busy.start(12)
            self.action.configure(text="取消", command=self.cancel)
        else:
            self.busy.stop()
            self.busy.pack_forget()
            self.action.configure(text="开始扫描", command=self.scan, state="normal")
            if not self.history:
                self.open_button.state(["disabled"])
            if len(self.history) < 2:
                self.compare_button.state(["disabled"])

    def submit(self, label, job, then):
        if self.stop is not None:
            return
        self.stop = Event()
        self._lock(True)
        self._say(label)
        messages = SimpleQueue()
        Thread(target=_worker, args=(job, self.stop, messages), daemon=True).start()

        self.window.after(60, self._poll, messages, then)

    def _poll(self, messages, then):
        while True:
            try:
                kind, payload = messages.get_nowait()
            except Empty:
                self.window.after(60, self._poll, messages, then)
                return
            if kind == "progress":
                if not self.stop.is_set():
                    self._say(payload)
                continue
            if self.closing:
                self.window.destroy()
                return
            self.stop = None
            self._lock(False)
            if kind == "success":
                self._say("完成")
                then(payload)
            elif kind == "error":
                self.warnings = [payload]
                self.details.pack(side="right")
                self._say(payload, error=True)
            else:
                self._say("操作已取消")
            return

    def cancel(self, event=None):
        if self.stop is not None:
            self.stop.set()
            self.action.state(["disabled"])
            self._say("正在取消，等待当前操作结束…")

    def close(self):
        if self.stop is None:
            self.window.destroy()
        else:
            self.closing = True
            self.cancel()

    def browse(self, event=None):
        if self.stop is not None:
            return
        path = filedialog.askdirectory(parent=self.window, title="选择扫描目录", mustexist=True)
        if path:
            self.path.set(os.path.normpath(path))
            self.refresh()

    def _target(self):
        root = self.path.get().strip().strip('"')
        if not root:
            self._say("请先选择目录。", error=True)
            return None
        self.path.set(root)
        return root

    def refresh(self, event=None):
        root = self._target()
        if not root or self.stop is not None:
            return
        self._clear()
        self._history([])

        warnings = []

        def ready(items):
            self._history(items)
            if warnings:
                self.warnings = warnings
                self.details.pack(side="right")
            if items:
                self._summary_values(items[-1])
                self.tabs.select(self.timeline)
            self._say(f"{root}    {len(items)} 份历史快照。点击开始扫描可保存新快照。")

        self.submit("正在读取历史记录…", lambda stop, progress:
                    self.service.list_history(root, self.history_dir, warnings), ready)

    def scan(self):
        root = self._target()
        if not root or self.stop is not None:
            return
        identities = self.identities.get()
        # Release the previous tree before the service loads two more snapshots.
        self._clear()
        self._history([])

        def job(stop, progress):
            report = self.service.scan(root, self.history_dir, topn=20, files=5,
                                       identities=identities, cancel=stop, progress=progress)
            return report, self.service.list_history(root, self.history_dir)

        def ready(result):
            report, items = result
            self._history(items)
            self._report(report)

        self.submit("正在扫描，完成后自动保存快照…", job, ready)

    def compare(self):
        if self.stop is not None:
            return
        old, new = self.old.current(), self.new.current()
        if old < 0 or new <= old:
            self._say("请选择较早的起始快照和较晚的结束快照。", error=True)
            return
        a, b = self.history[old], self.history[new]
        self._clear()
        self.submit("正在对比快照…", lambda stop, progress:
                    self.service.compare(a, b, topn=20, files=5, cancel=stop), self._report)

    def open_snapshot(self, event=None):
        if self.stop is not None or not self.archive.selection():
            return
        item = self.history[int(self.archive.selection()[0])]
        self._clear()

        def ready(data):
            self._summary_values(item)
            self.explorer.show(data)
            self.tabs.select(self.explorer)
            self._say(f"{item.root}    快照时间 {item.timestamp:%Y-%m-%d %H:%M:%S}")

        self.submit("正在读取快照…", lambda stop, progress: self.service.load_tree(item, cancel=stop), ready)

    def _summary_values(self, item=None, report=None):
        amounts = [item.size if item else None, None, None, None]
        headings = ["目录占用", "文件增长", "文件释放", "文件净变化"]
        if report:
            amounts[1] = report.growth
            if report.previous is None:
                headings[1] = "近 7 天新增估算"
            else:
                amounts[2:] = [report.release, report.net]
        for i in range(4):
            self.headings[i].configure(text=headings[i])
            self.metrics[i].configure(text=amount(amounts[i], signed=i == 3))
        self.usage.configure(value=0)
        info = "快照会记录目录大小和所在卷的使用情况"
        if item:
            info = f"整卷已用 {amount(item.used)} / {amount(item.total)}     可用 {amount(item.free)}"
            if item.total and item.used is not None:
                self.usage.configure(value=item.used / item.total * 100)
            if report and report.disk_delta is not None:
                info += f"     整卷变化 {amount(report.disk_delta, signed=True)}"
        self.volume.configure(text=info)

    def _history(self, items):
        self.history = items
        self.archive.delete(*self.archive.get_children())
        names = [f"{item.timestamp:%Y-%m-%d %H:%M:%S}  #{i+1}" for i, item in enumerate(items)]
        for i, item in enumerate(items):
            self.archive.insert("", 0, iid=str(i), values=(
                names[i] + ("   部分缺失" if item.incomplete else ""), amount(item.size),
                amount(item.used), amount(item.free)))
        self.trend.set_history(items)
        for box in (self.old, self.new):
            box.configure(values=names)
            box.set("")
        if items:
            self.old.current(max(0, len(items) - 2))
            self.new.current(len(items) - 1)
            self._pick_history(len(items) - 1)
        self._lock(False)

    def _pick_history(self, index):
        self.archive.selection_set(str(index))
        self.archive.focus(str(index))
        self.archive.see(str(index))

    def _highlight(self, event):
        if self.archive.selection():
            self.trend.index = int(self.archive.selection()[0])
            self.trend.draw()

    def _clear(self):
        self._summary_values()
        self.rows.delete(*self.rows.get_children())
        self.selection.set("")
        self.paths.clear()
        self.explorer.show(None)
        self.warnings = []
        self.details.pack_forget()
        self.note.set("扫描目录或对比两份历史快照后，在这里查看增长来源。")
        self.empty_title.configure(text="先选一个目录，建立空间快照")
        self.empty_text.configure(text="首次扫描会估算最近 7 天的新增文件，后续扫描将与上次记录对比。")
        self.empty.place(relx=.5, rely=.53, anchor="center")

    def _report(self, report):
        self._clear()
        item = report.snapshot
        self._summary_values(item, report)
        if report.rows:
            self.empty.place_forget()
        else:
            self.empty_title.configure(text="没有符合条件的增长目录")
            self.empty_text.configure(text="可在占用分布中查看目录树，或选择其他时间的快照对比。")
        stamp = item.timestamp.strftime("%Y-%m-%d %H:%M:%S")
        if report.previous:
            info = f"{report.previous.timestamp:%Y-%m-%d %H:%M:%S}   →   {stamp}"
        else:
            info = f"{stamp}    首次扫描，按文件创建时间与当前大小估算"
        self.note.set(info + "    ·    直属文件净增长前 20 个目录")
        self.explorer.show(report.tree)
        for i, row in enumerate(report.rows):
            key = self.rows.insert("", "end", text=row.path, open=(i == 0),
                                   values=(amount(row.growth), amount(row.release),
                                           amount(row.net, signed=True)))
            self.paths[key] = row.path
            if i == 0:
                self.rows.selection_set(key)
            for change in row.files:
                child = self.rows.insert(key, "end", text=os.path.basename(change.path),
                                         values=(amount(change.delta), "", ""), tags="file")
                self.paths[child] = change.path
        self.warnings = list(report.warnings)
        if report.moves:
            self.warnings.append(f"发现 {len(report.moves)} 个移动或重命名的文件（最多列出 20 个）")
            self.warnings.extend(f"{move.old} → {move.new}" for move in report.moves[:20])
        if self.warnings:
            self.details.configure(text="查看提示")
            self.details.pack(side="right")
        self.tabs.select(self.ranking)
        hint = "展开目录可查看最多 5 个主要增长文件" if report.rows else "没有符合条件的增长目录"
        self._say(f"{item.root}    {hint}")

    def _select_row(self, event):
        if self.rows.selection():
            self.selection.set(self.paths.get(self.rows.selection()[0], ""))


def launch(root=None, history_dir="./history"):
    """Start the GUI without scanning anything until requested."""
    from dmd import service
    window = tk.Tk()
    DiskApp(window, service, root, history_dir)
    window.mainloop()
