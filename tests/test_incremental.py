import os
from pathlib import Path
import struct
from tempfile import TemporaryDirectory
from threading import Event, Timer
import unittest
from unittest.mock import Mock, patch

from dmd import incremental as inc
from dmd.scanner import scan_tree
from dmd.watch_windows import _unpack


def by_path(tree, path):
    return next(child[str(path)] for child in next(iter(tree.values()))["children"]
                if str(path) in child)


class IncrementalTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cancel = Event()
        self.options = dict(exclude=(), cancel=self.cancel, progress=None, identities=True)

    def refresh(self, tree, events):
        changes = inc._batch(str(self.root), events, self.options["exclude"])
        return inc._refresh(tree, changes, self.options)

    def test_file_write_copies_only_ancestors(self):
        target = self.root / "edited"
        neighbor = self.root / "untouched"
        target.mkdir()
        neighbor.mkdir()
        data = target / "数据.txt"
        data.write_bytes(b"abc")
        old = scan_tree(self.root, identities=True)
        data.write_bytes(b"abcdefgh")
        events = [(3, "edited"), (3, os.path.join("edited", "数据.txt"))]
        with patch.object(inc, "scan_tree", side_effect=AssertionError("unexpected rescan")):
            new = self.refresh(old, events)
        self.assertIs(by_path(old, neighbor), by_path(new, neighbor))
        self.assertEqual(old[str(self.root)]["size"], 3)
        self.assertEqual(new[str(self.root)]["size"], 8)
        self.assertEqual(by_path(new, target)["size"], 8)
        self.assertTrue(inc._same_tree(new, scan_tree(self.root, identities=True), self.cancel))

    def test_subtree_move_and_type_swap(self):
        old_folder = self.root / "a"
        new_folder = self.root / "b"
        old_folder.mkdir()
        (old_folder / "data").write_bytes(b"12345")
        tree = scan_tree(self.root, identities=True)
        old_folder.rename(new_folder)
        moved = self.refresh(tree, [(4, "a"), (5, "b")])
        self.assertEqual(len(moved[str(self.root)]["children"]), 1)
        self.assertEqual(by_path(moved, new_folder)["size"], 5)
        new_folder.rename(old_folder)
        new_folder.write_bytes(b"file")
        swapped = self.refresh(moved, [(1, "b"), (1, "a")])
        self.assertEqual(swapped[str(self.root)]["size"], 9)
        self.assertEqual(by_path(swapped, new_folder)["type"], "file")
        self.assertEqual(by_path(moved, new_folder)["type"], "folder")

    def test_exclusions_honor_component_boundaries(self):
        history = self.root / "history"
        events = [(1, "history"), (3, os.path.join("history", "snapshot.json.gz")),
                  (3, "history_copy")]
        changes = inc._batch(str(self.root), events, (history,))
        self.assertEqual(list(changes.children), ["history_copy"])
        for bad in ("", "..", os.path.join("..", "foo"), "A:file", "/foo", "a\0b"):
            with self.subTest(name=bad), self.assertRaises(OSError):
                inc._batch(str(self.root), [(1, bad)], ())

    def test_never_follow_replaced_ancestor(self):
        sub = self.root / "local"
        sub.mkdir()
        (sub / "data").write_bytes(b"012")
        old = scan_tree(self.root)
        with patch.object(inc, "is_link_or_junction", side_effect=lambda p: Path(p) == sub), \
                patch.object(inc, "scan_file", side_effect=AssertionError("followed link")):
            new = self.refresh(old, [(3, os.path.join("local", "data"))])
        self.assertEqual(new[str(self.root)]["size"], 0)

    def test_no_duplicate_snapshot_from_order_or_unchanged_notification(self):
        (self.root / "a").write_bytes(b"same")
        (self.root / "b").write_bytes(b"size")
        old = scan_tree(self.root, identities=True)
        new = self.refresh(old, [(3, "a"), (3, "b")])
        new[str(self.root)]["children"].reverse()
        self.assertTrue(inc._same_tree(old, new, self.cancel))

    def test_overflow_rebuilds_and_releases_handles(self):
        before, after = Mock(), Mock()
        before.poll.return_value = None
        stream = inc.watch_trees(self.root)
        with patch.object(inc, "_open_reader", side_effect=[before, after]):
            first, mode = next(stream)
            self.assertEqual(mode, "full")
            (self.root / "new").write_bytes(b"12")
            with self.assertLogs("dmd.incremental", level="WARNING"):
                second, mode = next(stream)
            self.assertEqual(mode, "full")
            self.assertEqual(first[str(self.root)]["size"], 0)
            self.assertEqual(second[str(self.root)]["size"], 2)
            stream.close()
        before.close.assert_called_once()
        after.close.assert_called_once()

    def test_periodic_reconciliation_and_polling_fallback(self):
        self.assertIsNone(inc._collect(Mock(), self.cancel, 0.1, -1))
        with patch.object(inc, "_open_reader", return_value=None):
            stream = inc.watch_trees(self.root, cancel=self.cancel, interval=0.01)
            next(stream)
            (self.root / "new").write_bytes(b"12")
            tree, mode = next(stream)
            self.assertEqual((tree[str(self.root)]["size"], mode), (2, "full"))
            self.cancel.set()
            self.assertIsNone(next(stream, None))

    def test_bad_intervals(self):
        for value in (0, float("nan"), float("inf"), -1):
            with self.assertRaises(ValueError):
                next(inc.watch_trees(self.root, interval=value))

    def test_windows_notification_parser(self):
        name = "文件.bin".encode("utf-16-le")
        one = struct.pack("<III", 0, 1, len(name)) + name
        self.assertEqual(_unpack(one), [(1, "文件.bin")])
        for invalid in (one[:-1], b"", struct.pack("<III", 4, 1, 2) + b"ab"):
            self.assertIsNone(_unpack(invalid))

    @unittest.skipUnless(os.name == "nt", "Windows directory notifications")
    def test_windows_live_in_temporary_directory(self):
        history = self.root / "history"
        parent = self.root / "child"
        parent.mkdir()
        stream = inc.watch_trees(self.root, exclude=(history,), identities=True,
                                 cancel=self.cancel, interval=0.05, reconcile=60)
        self.addCleanup(stream.close)
        timer = Timer(5, self.cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        first, mode = next(stream)
        self.assertEqual(mode, "full")
        history.mkdir()
        (history / "ignored").write_bytes(b"1234567")
        path = parent / "change.txt"
        path.write_bytes(b"abc")
        added, mode = next(stream)
        self.assertEqual((added[str(self.root)]["size"], mode), (3, "incremental"))
        path.write_bytes(b"abcdef")
        changed, mode = next(stream)
        self.assertEqual((changed[str(self.root)]["size"], mode), (6, "incremental"))
        destination = self.root / "moved"
        path.rename(destination)
        moved, mode = next(stream)
        self.assertEqual(mode, "incremental")
        self.assertEqual(by_path(moved, destination)["size"], 6)
        destination.unlink()
        deleted, mode = next(stream)
        self.assertEqual((deleted[str(self.root)]["size"], mode), (0, "incremental"))
        self.assertEqual(first[str(self.root)]["size"], 0)
        self.assertEqual(changed[str(self.root)]["size"], 6)
        self.cancel.set()
        self.assertIsNone(next(stream, None))
