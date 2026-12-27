"""Tk charts. The geometry functions can also run without a display."""
import ntpath
import tkinter as tk
from tkinter import font

INK = "#132F46"
TEAL = "#087E79"
MUTED = "#526C80"
LINE = "#DCE7EE"
PAPER = "#FFFFFF"
PALETTE = ("#176A77", "#255788", "#417379", "#555586",
           "#217F77", "#466997", "#8C4D38", "#486780")


def amount(value, signed=False):
    """Render logical byte counts with binary prefixes."""
    if value is None:
        return "—"
    number = abs(value)
    sign = "−" if value < 0 else "+" if signed and value else ""
    for unit in ("B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB"):
        if round(number, 2) < 1024 or unit == "EiB":
            return f"{sign}{number:,.0f} B" if unit == "B" else f"{sign}{number:,.2f} {unit}"
        number /= 1024


def basename(path):
    return ntpath.basename(path.rstrip("/\\")) or path


def layout(sizes, width, height):
    """Bisect a sorted list of positive weights along each rectangle's longer axis."""
    result = []
    if not sizes or width <= 0 or height <= 0:
        return result

    def partition(start, end, x, y, w, h, total):
        if end - start == 1:
            result.append((x, y, x + w, y + h))
            return
        cut = start + 1
        weight = sizes[start]
        while cut < end - 1 and 2 * weight + sizes[cut] <= total:
            weight += sizes[cut]
            cut += 1
        ratio = weight / total
        if w >= h:
            partition(start, cut, x, y, w * ratio, h, weight)
            partition(cut, end, x + w * ratio, y, w * (1 - ratio), h, total - weight)
        else:
            partition(start, cut, x, y, w, h * ratio, weight)
            partition(cut, end, x, y + h * ratio, w, h * (1 - ratio), total - weight)

    if min(sizes) > 0:
        partition(0, len(sizes), 0, 0, width, height, sum(sizes))
    return result


def _fit(face, text, width):
    if face.measure(text) <= width:
        return text
    while len(text) > 1 and face.measure(text + "…") > width:
        text = text[:-1]
    return text + "…" if face.measure(text + "…") <= width else ""


class Treemap(tk.Canvas):
    """Each tile points to a child of the selected directory."""
    def __init__(self, parent, select, caption):
        super().__init__(parent, bg=PAPER, highlightthickness=0, width=80, height=80)
        self.select = select
        self.caption = caption
        self.tiles = []
        self.label = font.Font(root=self, font="TkDefaultFont")
        self.subtitle = ""
        self.bind("<Configure>", self.draw)
        self.bind("<Leave>", self._reset)
        self.bind("<Motion>", self._hover)
        self.bind("<Button-1>", self._pick)

    def set_tiles(self, items, subtitle):
        self.tiles = items
        self.subtitle = subtitle
        self._reset()
        self.draw()

    def _reset(self, event=None):
        self.configure(cursor="")
        self.caption.set(self.subtitle)

    def _current(self):
        tags = self.gettags("current")
        if tags and tags[0].startswith("t"):
            return self.tiles[int(tags[0][1:])]

    def _pick(self, event):
        tile = self._current()
        if tile and tile[0]:
            self.select(tile[0])

    def _hover(self, event):
        tile = self._current()
        if not tile:
            self._reset()
            return
        key, title, size = tile
        self.configure(cursor="hand2" if key else "")
        self.caption.set(f"{title}    {amount(size)}")

    def draw(self, event=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if not self.tiles:
            self.create_text(w / 2, h / 2, text="当前目录没有可展示的文件", fill=MUTED)
            return
        rects = layout([t[2] for t in self.tiles], w, h)
        for index, (tile, rect) in enumerate(zip(self.tiles, rects)):
            key, title, size = tile
            x, y, right, bottom = rect
            if min(right - x, bottom - y) < 3:
                continue
            tag = f"t{index}"
            self.create_rectangle(x + 1, y + 1, right - 1, bottom - 1,
                                  fill=PALETTE[index % len(PALETTE)] if key else "#607789",
                                  outline="", tags=tag)
            width = right - x - 18
            if width > 24 and bottom - y > self.label.metrics("linespace") + 14:
                text = _fit(self.label, title, width)
                if bottom - y > 2 * self.label.metrics("linespace") + 16:
                    text += "\n" + _fit(self.label, amount(size), width)
                self.create_text(x + 9, y + 7, text=text, font=self.label,
                                 anchor="nw", fill=PAPER, tags=tag)


class Trend(tk.Canvas):
    """Logical size by snapshot, in chronological order."""
    def __init__(self, parent, select):
        super().__init__(parent, bg=PAPER, height=156, width=80, highlightthickness=0)
        self.history = []
        self.index = -1
        self.select = select
        self.bind("<Configure>", self.draw)
        self.bind("<Button-1>", self._pick)

    def _pick(self, event):
        if self.history:
            t = (event.x - self.left) / max(1, self.right - self.left)
            self.select(round(max(0, min(1, t)) * (len(self.history) - 1)))

    def set_history(self, history):
        self.history = history
        self.index = len(history) - 1
        self.draw()

    def draw(self, event=None):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        self.left, self.right = 106, w - 20
        if not self.history or w < 180 or h < 50:
            self.create_text(w / 2, h / 2, text="扫描后可在这里查看目录占用趋势", fill=MUTED)
            return
        n = len(self.history)
        sizes = [item.size for item in self.history if item.size is not None]
        if not sizes:
            return
        top, bottom = 18, h - 32
        low, high = min(sizes), max(sizes)
        if low == high:
            low, high = 0, max(high * 1.25, 1)
        for t in (0, .5, 1):
            y = bottom - t * (bottom - top)
            self.create_line(self.left, y, self.right, y, fill=LINE)
            self.create_text(self.left - 10, y, anchor="e", fill=MUTED,
                             text=amount(round(low + (high - low) * t)))
        points = []
        for i, item in enumerate(self.history):
            x = self.left + (self.right - self.left) * (i / (n - 1) if n > 1 else .5)
            if item.size is None:
                if len(points) > 1:
                    self.create_line(points, fill=TEAL, width=2)
                points = []
                continue
            y = bottom - (item.size - low) / (high - low) * (bottom - top)
            points.append((x, y))
            if n <= 80 or i == self.index:
                r = 5 if i == self.index else 3
                self.create_oval(x-r, y-r, x+r, y+r, fill=INK if i == self.index else TEAL,
                                 outline=PAPER, tags="point")
        if len(points) > 1:
            self.create_line(points, fill=TEAL, width=2)
        self.tag_raise("point")
        indices = (0,) if n == 1 else (0, n - 1)
        for i in indices:
            self.create_text(self.left if i == 0 else self.right, h - 12,
                             anchor="w" if i == 0 else "e", fill=MUTED,
                             text=self.history[i].timestamp.strftime("%Y-%m-%d %H:%M"))
