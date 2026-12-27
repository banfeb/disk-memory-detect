import gzip
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import mmh3

from dmd.file_manager.json_file_manager import (
    TimesJSONFileManager, read_tree, snapshots, write_tree)
from dmd.scanner import ScanCancelled
from tests.test_analysis import file, folder


class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name) / "history"
        self.manager = TimesJSONFileManager(self.directory, prefix="12")
        self.tree = folder("R", file("R/汉字.json", 9), folder("R/empty"))

    def test_first_run_unique_atomic_and_no_cleanup(self):
        self.assertIsNone(self.manager.load())
        a = self.manager.save(self.tree)
        b = self.manager.save(self.tree)
        self.assertNotEqual(a, b)
        extra = self.directory / "other.json"
        extra.write_text("unrelated")
        os.utime(extra, (0, 0))
        self.assertEqual(self.manager.run(), self.tree)
        self.assertEqual(extra.read_text(), "unrelated")
        self.assertEqual(len(list(self.directory.iterdir())), 3)
        with patch("dmd.file_manager.json_file_manager.write_tree", side_effect=OSError("full")):
            with self.assertRaises(OSError):
                self.manager.save(self.tree)
        self.assertEqual(len(list(self.directory.iterdir())), 3)

    def test_strict_match_and_corrupt_fallback(self):
        self.directory.mkdir()
        for name in ["other.json", "123_20261212_010000.json.gz", "12_backup.gz"]:
            (self.directory / name).write_bytes(b"other")
        self.assertIsNone(self.manager.load())
        write_tree(self.directory / "12_20260101_000000.json.gz", self.tree)
        (self.directory / "12_20261212_000000.json.gz").write_bytes(b"broken")
        with self.assertLogs("dmd.file_manager.json_file_manager", level="WARNING"):
            self.assertEqual(self.manager.load(), self.tree)

    def test_legacy_prefix_alias_and_validation(self):
        self.directory.mkdir()
        original = "R/"
        old = folder(original, file("R/中文", 12))
        path = self.directory / f"{mmh3.hash(original)}_20251231_235959.json.gz"
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(old, f, indent=4, ensure_ascii=False)
        self.assertEqual(snapshots("R", self.directory)[0].size, 12)
        self.assertEqual(read_tree(path, "R"), old)
        self.assertFalse(snapshots("other", self.directory))
        with self.assertRaises(ValueError):
            read_tree(path, "other")

    def test_streamed_wide_and_nested_tree(self):
        self.directory.mkdir()
        tree = folder("R", *[folder(f"R/{i}", file(f"R/{i}/test", i), folder(f"R/{i}/empty"))
                             for i in range(1900)])
        target = self.manager.save(tree)
        self.assertEqual(read_tree(target), tree)
        with gzip.open(target, "rt", encoding="utf-8") as stream:
            self.assertEqual(json.load(stream), tree)
        token = threading.Event()
        token.set()
        with self.assertRaises(ScanCancelled):
            write_tree(self.directory / "cancel.gz", tree, token)

    def test_deep_tree_roundtrip_and_validation(self):
        tree = file("R/" + "a/" * 450 + "leaf", 7)
        for level in range(450, -1, -1):
            tree = folder("R" + "/a" * level, tree)
        result = read_tree(self.manager.save(tree))
        for _ in range(451):
            result = next(iter(result.values()))["children"][0]
        self.assertEqual(next(iter(result.values()))["size"], 7)
        bad = (folder("R", file("R/f", 7), file("R/f", 8)),
               folder("R", file("R/f", 7, created=[])))
        for record in bad:
            with self.assertRaises(ValueError):
                read_tree(self.manager.save(record))
