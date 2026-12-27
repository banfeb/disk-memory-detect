import os
import stat
import tempfile
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from dmd.scanner import (
    ScanCancelled, io_path, is_link_or_junction, scan_file, scan_tree,
)


def children(node):
    return dict(next(iter(item.items())) for item in node["children"])


class ScannerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_legacy_keys_single_enumeration_and_totals(self):
        sub = self.root / "子目录"
        sub.mkdir()
        (sub / "empty").mkdir()
        (self.root / "one").write_bytes(b"a")
        (sub / "two").write_bytes(b"bc")
        root = self.root.as_posix() + "/"
        reports = []
        with patch("dmd.scanner.os.scandir", wraps=os.scandir) as listing:
            snapshot = scan_tree(root, progress=lambda n, p: reports.append((n, p)))
        self.assertEqual(listing.call_count, 3)
        self.assertEqual(reports[-1], (4, root))
        self.assertEqual(snapshot[root]["size"], 3)
        directory = children(snapshot[root])[os.path.join(root, "子目录")]
        self.assertEqual(directory["size"], 2)
        self.assertEqual(children(directory)[os.path.join(root, "子目录", "empty")]["size"], 0)
        file = children(directory)[os.path.join(root, "子目录", "two")]
        self.assertEqual(set(file), {"size", "type", "creation_time"})
        self.assertEqual(file["size"], 2)

    def test_exact_exclusion_does_not_skip_similar_paths(self):
        for name in ["history", "history-copy"]:
            (self.root / name).mkdir()
            (self.root / name / "file").write_bytes(b"a")
        (self.root / "ignored").write_bytes(b"bc")
        with patch("dmd.scanner.os.scandir", wraps=os.scandir) as listing:
            result = scan_tree(self.root, exclude=(self.root / "history", self.root / "ignored"))
        self.assertEqual(listing.call_count, 2)
        self.assertEqual(result[str(self.root)]["size"], 1)
        with self.assertRaises(ValueError):
            scan_tree(self.root, exclude=[self.root])

    def test_identity_survives_rename_when_available(self):
        file = self.root / "original"
        file.write_bytes(b"payload")
        tree = scan_tree(self.root, identities=True)
        before = children(tree[str(self.root)])[str(file)]
        after = scan_file(file.rename(self.root / "renamed"), identities=True)
        self.assertEqual(before["size"], 7)
        info = os.stat(self.root / "renamed")
        if info.st_ino and info.st_nlink == 1:
            self.assertEqual(before["file_id"], after["file_id"])
        self.assertIsNone(scan_file(self.root))
        with self.assertRaises(FileNotFoundError):
            scan_file(file)

    def test_hard_links_cannot_be_mistaken_for_moves(self):
        info = SimpleNamespace(st_mode=stat.S_IFREG, st_ctime=1000, st_size=7,
                               st_ino=33, st_dev=11, st_nlink=2)
        with patch("dmd.scanner.os.lstat", return_value=info):
            file = scan_file(self.root / "link", identities=True)
        self.assertEqual(file["size"], 7)
        self.assertNotIn("file_id", file)

    def test_root_errors_propagate(self):
        file = self.root / "file"
        file.touch()
        with self.assertRaises(NotADirectoryError):
            scan_tree(file)
        with self.assertRaises(FileNotFoundError):
            scan_tree(self.root / "missing")
        with patch("dmd.scanner.os.scandir", side_effect=PermissionError("denied")):
            with self.assertRaises(PermissionError):
                scan_tree(self.root)

    def test_unreadable_child_does_not_invalidate_siblings(self):
        (self.root / "known").write_bytes(b"data")
        private = self.root / "private"
        private.mkdir()
        real_scandir = os.scandir

        def listing(path):
            if path == io_path(private):
                raise PermissionError("denied")
            return real_scandir(path)

        with patch("dmd.scanner.os.scandir", side_effect=listing):
            result = scan_tree(self.root)[str(self.root)]
        self.assertNotIn("error", result)
        self.assertEqual(result["size"], 4)
        failed = children(result)[str(private)]
        self.assertEqual(failed["type"], "folder")
        self.assertIn("denied", failed["error"])

    def test_disappearing_file_is_marked_unknown(self):
        entry = Mock()
        entry.name = "missing"
        entry.is_dir.return_value = False
        entry.stat.side_effect = FileNotFoundError("gone")
        with patch("dmd.scanner.os.scandir", return_value=nullcontext([entry])):
            result = scan_tree(self.root)[str(self.root)]
        self.assertNotIn("error", result)
        self.assertIn("gone", children(result)[str(self.root / "missing")]["error"])

    def test_links_and_windows_junctions_are_skipped(self):
        sub = self.root / "cycle"
        sub.mkdir()
        real_lstat = os.lstat
        for info in (
            SimpleNamespace(st_mode=stat.S_IFLNK),
            SimpleNamespace(st_mode=stat.S_IFDIR, st_file_attributes=0x400,
                            st_reparse_tag=0xA0000003),
        ):
            def lstat(path):
                return info if path == io_path(sub) else real_lstat(path)

            with patch("dmd.scanner.os.lstat", side_effect=lstat):
                self.assertTrue(is_link_or_junction(sub))
                self.assertIsNone(scan_file(sub))
                with self.assertRaises(OSError):
                    scan_tree(sub)
                self.assertEqual(scan_tree(self.root)[str(self.root)]["children"], [])

    def test_invalid_creation_time_is_json_safe(self):
        for t in (float("nan"), float("inf"), -1, 10**500, 253402300800, None, "bad"):
            info = SimpleNamespace(st_mode=stat.S_IFREG, st_ctime=t, st_size=1)
            with patch("dmd.scanner.os.lstat", return_value=info):
                self.assertIsNone(scan_file(self.root / "f")["creation_time"])

    def test_cancellation_before_and_during_enumeration(self):
        event = threading.Event()
        event.set()
        with self.assertRaises(ScanCancelled):
            scan_tree(self.root, cancel=event)
        event.clear()
        (self.root / "f").touch()
        with self.assertRaises(ScanCancelled):
            scan_tree(self.root, cancel=event, progress=lambda *_: event.set())

    @unittest.skipUnless(os.name == "nt", "Windows extended paths")
    def test_long_paths_are_only_prefixed_for_io(self):
        with tempfile.TemporaryDirectory(dir=io_path(self.root)) as location:
            short = str(self.root / os.path.basename(location))
            file = os.path.join(short, "x" * 130, "y" * 130, "data")
            os.makedirs(io_path(os.path.dirname(file)))
            Path(io_path(file)).write_bytes(b"123")
            result = scan_tree(short)[short]
            self.assertEqual(result["size"], 3)
            while result["type"] == "folder":
                key, result = next(iter(children(result).items()))
            self.assertEqual(key, file)
