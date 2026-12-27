from contextlib import closing, redirect_stderr, redirect_stdout
from dataclasses import replace
from datetime import datetime, timedelta
import gzip
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
from unittest.mock import patch

import mmh3

from dmd import service
from dmd.cli.main import main
from dmd.scanner import ScanCancelled
from tests.test_analysis import file, folder


class ServiceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "测试"
        self.root.mkdir()
        self.history = self.root / "history"
        self.target = self.root / "test.txt"
        self.target.write_bytes(b"abcd")

    def scan(self, **options):
        return service.scan(self.root, self.history, **options)

    def entries(self):
        return service.list_history(self.root, self.history)

    def cli(self, command, *args):
        out = io.StringIO()
        errors = io.StringIO()
        with redirect_stdout(out), redirect_stderr(errors):
            code = main([command, str(self.root), "--history-dir", str(self.history), *args])
        return code, out.getvalue(), errors.getvalue()

    def test_cli_run_history_compare(self):
        code, text, err = self.cli("run", "--topn", "5", "--lookback_days", "2")
        self.assertEqual(code, 0, err)
        self.assertIn("首次扫描估算", text)
        self.assertIn("test.txt", text)
        self.target.write_bytes(b"abcdefgh")
        code, text, err = self.cli("run", "--minsize", "4")
        self.assertEqual(code, 0, err)
        self.assertIn("净变化 +4 B", text)
        self.assertIn("所在卷已用空间变化", text)
        self.assertEqual([s.size for s in self.entries()], [4, 8])
        self.target.write_bytes(b"x")
        self.scan()
        start, mid, end = [os.path.basename(s.path) for s in self.entries()]
        with patch("dmd.service.scan_tree", side_effect=AssertionError("offline only")):
            self.assertIn(mid, self.cli("history", "--days", "1")[1])
            code, text, err = self.cli("compare", "--from", start, "--to", mid, "--files", "0")
            self.assertEqual(code, 0, err)
            self.assertNotIn("test.txt", text)
            self.assertIn("净变化 +4 B", text)
            self.assertIn("净变化 -7 B", self.cli("compare")[1])
            self.assertIn("净变化 -3 B", self.cli("compare", "--days", "1")[1])
            self.assertEqual(self.cli("compare", "--from", end, "--to", start)[0], 1)
            self.assertEqual(len(self.entries()), 3)

    def test_date_range_inclusive(self):
        base = self.scan().snapshot
        entries = [replace(base, timestamp=datetime(2026, 6, 1, 11) + timedelta(days=i))
                   for i in range(5)]
        self.assertEqual(service.select_history(entries, "2026-06-02", "2026-06-04"), entries[1:4])
        self.assertEqual(service.select_history(entries, days=2), entries[-3:])
        with self.assertRaises(ValueError):
            service.select_history(entries, start="missing")

    def test_branch_summary_is_disjoint_and_keeps_direct_ranking(self):
        self.scan()
        packages = self.root / "python" / "lib" / "packages"
        for name in ("one", "two", "three"):
            dest = packages / name
            dest.mkdir(parents=True)
            (dest / "data").write_bytes(b"12345")
        self.target.write_bytes(b"abcdefgh")
        r = self.scan(summary=True)
        self.assertEqual((r.branches[0].path, r.branches[0].growth), (str(packages), 15))
        self.assertEqual(sum(row.growth for row in r.branches), r.growth)
        self.assertEqual([row.net for row in r.rows], [5, 5, 5, 4])
        output = self.cli("compare", "--topn", "1", "--summary")[1]
        self.assertIn(str(packages), output)
        self.assertIn("3 个增长目录", output)

    def test_cancel_and_missing_root_do_not_write(self):
        token = threading.Event()
        with self.assertRaises(ScanCancelled):
            self.scan(cancel=token, progress=lambda *a: token.set())
        self.assertFalse(self.history.exists())
        with self.assertRaises(OSError):
            service.scan(self.root / "missing", self.history)
        with self.assertRaises(ValueError):
            service.scan(self.root, self.root)
        self.assertFalse(self.history.exists())

    def test_legacy_tree_and_broken_latest(self):
        self.history.mkdir()
        old_root = str(self.root) + os.sep
        data = folder(old_root, file(str(self.target), 1),
                      folder(str(self.history), file(str(self.history / "old"), 999)))
        name = f"{mmh3.hash(old_root)}_20230101_030405.json.gz"
        with gzip.open(self.history / name, "wt", encoding="utf8") as f:
            json.dump(data, f, indent=4, ensure_ascii=False)
        (self.history / "123_20260101_000000.json.gz").write_bytes(b"bad")
        self.assertIn("异常快照", self.scan().warnings[0])
        self.assertEqual(service.compare(*self.entries()).net, 3)
        self.assertTrue((self.history / name).exists())

    def test_load_failure_after_valid_header_falls_back(self):
        first = self.scan()
        second = self.scan()
        path = Path(second.snapshot.path)
        root = str(self.root)
        data = {root: {"size": 1, "type": "folder", "children": [{}]}}
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(data, f)
        self.target.write_bytes(b"abcdefghij")
        third = self.scan()
        self.assertEqual(third.previous.path, first.snapshot.path)
        self.assertTrue(third.warnings)
        self.assertEqual(third.net, 6)

    def test_rename_and_growth(self):
        first = self.scan(identities=True)
        dest = self.root / "renamed.txt"
        self.target.rename(dest)
        dest.write_bytes(b"abcdefghijkl")
        second = self.scan(identities=True)
        if not next(iter(first.tree[str(self.root)]["children"][0].values())).get("file_id"):
            self.skipTest("file ID not supported")
        self.assertEqual((len(second.moves), second.growth, second.release), (1, 8, 0))
        repeat = service.compare(*self.entries())
        self.assertEqual(repeat.moves, second.moves)

    def test_invalid_cli(self):
        for args in (("run", "--topn", "0"), ("run", "--minsize", "-1"),
                     ("run", "--lookback-days", "-1"), ("watch", "--interval", "nan"),
                     ("compare", "--days", "0")):
            with self.assertRaises(SystemExit) as error:
                self.cli(*args)
            self.assertEqual(error.exception.code, 2)
        self.assertEqual(self.cli("compare")[0], 1)
        self.assertFalse(self.history.exists())

    def test_signed_snapshot_filename_is_an_argument(self):
        name = "-1512825884_20251231_235959.json.gz"
        with patch.object(service, "select_history", return_value=[]) as select:
            self.assertEqual(self.cli("history", "--from", name, "--to", name)[0], 0)
        select.assert_called_once_with([], name, name, None)

    def test_watch_does_not_reopen_history_on_each_change(self):
        from dmd.scanner import scan_tree
        first = scan_tree(self.root)
        self.target.write_bytes(b"abcdefg")
        second = scan_tree(self.root)
        def fake(*args, **kwargs):
            yield first, "full"
            yield second, "incremental"
        with patch("dmd.incremental.watch_trees", fake):
            with closing(service.watch(self.root, self.history)) as stream:
                a = next(stream)
                b = next(stream)
                self.assertEqual((b.previous, b.net), (a.snapshot, 3))
        self.assertEqual(len(self.entries()), 2)
