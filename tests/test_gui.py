"""The Tk smoke tests use a withdrawn window and a temporary one-file target."""
import gc
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import Mock

try:
    import tkinter as tk
except ImportError:
    raise unittest.SkipTest("tkinter unavailable")

from dmd import service
from dmd.scanner import ScanCancelled
from dmd.ui.app import DiskApp
from dmd.ui.charts import amount, layout
from dmd.ui.explorer import ROW_LIMIT, largest_children


class ChartTests(unittest.TestCase):
    def test_amount(self):
        self.assertEqual(amount(None), "—")
        self.assertEqual(amount(42, True), "+42 B")
        self.assertEqual(amount(1024), "1.00 KiB")
        self.assertEqual(amount(-1024**3), "−1.00 GiB")

    def test_area_matches_weight_without_overlap(self):
        self.assertEqual(layout([], 400, 300), [])
        self.assertEqual(layout([0], 400, 300), [])
        sizes = [10, 7, 6, 4, 2, 1]
        tiles = layout(sizes, 400, 300)
        self.assertEqual(len(tiles), len(sizes))
        for i, (x, y, x1, y1) in enumerate(tiles):
            self.assertAlmostEqual((x1 - x) * (y1 - y), sizes[i] * 4000)
            for a, b, a1, b1 in tiles[:i]:
                self.assertTrue(x1 <= a or y1 <= b or a1 <= x or b1 <= y)

    def test_wide_directory_keeps_largest(self):
        node = {"children": [{str(n): {"size": n}} for n in range(ROW_LIMIT + 2)]}
        items = largest_children(node)
        self.assertEqual(len(items), ROW_LIMIT)
        self.assertEqual(items[0][1]["size"], ROW_LIMIT + 1)
        self.assertEqual(items[-1][1]["size"], 2)


class DesktopTests(unittest.TestCase):
    def setUp(self):
        # Release prior Tk variable cycles on the test thread, never a worker.
        gc.collect()
        try:
            self.window = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(str(exc))
        self.window.withdraw()
        self.addCleanup(gc.collect)
        self.addCleanup(self.window.destroy)
        self.errors = []
        self.window.report_callback_exception = lambda cls, exc, tb: self.errors.append(exc)
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.target = Path(scratch.name, "示例")
        self.target.mkdir()
        self.history = Path(scratch.name, "history")

    def wait(self, app):
        deadline = time.monotonic() + 8
        self.window.update()
        while app.stop is not None and time.monotonic() < deadline:
            time.sleep(0.01)
            self.window.update()
        self.assertFalse(self.errors)
        self.assertIsNone(app.stop, app.status.get())

    def test_small_scan_explore_and_compare_nonadjacent_history(self):
        folder = self.target / "名 称"
        folder.mkdir()
        file = folder / "sample.bin"
        app = DiskApp(self.window, service, self.target, self.history)
        self.wait(app)
        self.assertFalse(self.history.exists(), "opening GUI must not scan or save")
        app.identities.set(True)
        for count in (5, 15, 27):
            file.write_bytes(b"x" * count)
            app.action.invoke()
            self.wait(app)
            self.assertEqual(app.metrics[0]["text"], f"{count} B", app.status.get())
        self.assertEqual(len(app.history), 3)
        self.assertTrue(all(item.identities for item in app.history))
        self.assertEqual(app.metrics[3]["text"], "+12 B")
        app.old.current(0)
        app.new.current(2)
        app.compare_button.invoke()
        self.wait(app)
        self.assertEqual(app.metrics[3]["text"], "+22 B")
        self.assertEqual(set(app.paths.values()), {str(folder), str(file)})
        app._pick_history(0)
        app.open_button.invoke()
        self.wait(app)
        self.assertEqual(app.metrics[0]["text"], "5 B")
        tree = app.explorer
        self.assertEqual(len(tree.nodes), 2)
        tree.jump(tree.map.tiles[0][0])
        self.wait(app)
        self.assertEqual(tree.path.get(), str(folder))
        self.assertEqual(len(tree.nodes), 3)
        tree.up()
        self.wait(app)
        self.assertEqual(tree.path.get(), str(self.target))
        self.assertEqual(len(list(self.history.glob("*.gz"))), 3)

    def test_cancel_and_error_do_not_leave_controls_locked(self):
        backend = Mock()
        app = DiskApp(self.window, backend)
        self.wait(app)
        backend.scan.assert_not_called()
        app.path.set(str(self.target))

        def scan(*args, cancel, progress, **kwargs):
            progress(2, str(self.target))
            cancel.wait(3)
            raise ScanCancelled()

        backend.scan.side_effect = scan
        app.action.invoke()
        app.action.invoke()
        self.wait(app)
        self.assertIn("取消", app.status.get())
        backend.scan.side_effect = OSError("临时错误")
        app.action.invoke()
        self.wait(app)
        self.assertIn("临时错误", app.status.get())
        self.assertTrue(app.entry.instate(["!disabled"]))
        self.assertEqual(app.action["text"], "开始扫描")
