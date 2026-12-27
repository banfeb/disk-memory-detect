from datetime import datetime
import math
import random
import threading
import unittest
from unittest.mock import patch

from dmd.analysis import analyze, safe_time
from dmd.scanner import ScanCancelled


def file(path, size, created=5, **extras):
    return {path: {"size": size, "creation_time": created, "type": "file", **extras}}


def folder(path, *children, **extras):
    return {path: {"size": sum(next(iter(child.values()))["size"] for child in children),
                   "creation_time": 5, "children": list(children), "type": "folder", **extras}}


class AnalysisTests(unittest.TestCase):
    def test_offset_growth_and_release(self):
        def build(b, c):
            return folder("R", folder("R/A",
                          folder("R/A/B", file("R/A/B/b", b)),
                          folder("R/A/C", file("R/A/C/c", c))))
        r = analyze(build(0, 110), build(100, 0), minsize=100)
        self.assertEqual((r.growth, r.release, r.net), (100, 110, -10))
        self.assertEqual([(x.path, x.net) for x in r.rows], [("R/A/B", 100)])

    def test_parent_direct_only_and_new_subtrees(self):
        old = folder("R", file("R/d", 9))
        new = folder("R", file("R/f", 20), folder("R/B", folder("R/B/C", file("R/B/C/g", 35))))
        r = analyze(old, new)
        self.assertEqual([(x.path, x.net) for x in r.rows], [("R/B/C", 35), ("R", 11)])
        self.assertEqual((r.growth, r.release, r.net), (55, 9, 46))
        self.assertEqual(analyze(new, new).rows, [])

    def test_both_type_swaps(self):
        a = folder("R", file("R/x", 4))
        b = folder("R", folder("R/x", file("R/x/a", 11)))
        self.assertEqual(analyze(a, b).net, 7)
        self.assertEqual(analyze(b, a).net, -7)
        self.assertEqual(analyze(b, a).rows[0].net, 4)

    def test_first_scan_uses_files_only_with_upper_bound(self):
        now = 1_700_000_000
        tree = folder("R", folder("R/A", *[file(f"R/A/{i}", 10, now) for i in range(3)],
                                 file("R/A/old", 99, 1), file("R/A/future", 123, now + 1),
                                 file("R/A/invalid", 999, None)))
        for k in (1, 3):
            r = analyze(None, tree, now=now, topn=k, files=1, minsize=25)
            self.assertEqual((r.growth, r.rows[0].net), (30, 30))
            self.assertEqual(r.rows[0].files[0].path, "R/A/0")
        for ts in (None, -1, "bad", math.nan, math.inf):
            self.assertIsNone(safe_time(ts))
        self.assertEqual(safe_time(now * 1000), datetime.fromtimestamp(now))

    def test_error_not_deletion_or_creation(self):
        normal = folder("R", folder("R/A", file("R/A/f", 32)))
        broken = folder("R", folder("R/A", error="access denied"))
        for old, new in ((normal, broken), (broken, normal)):
            r = analyze(old, new)
            self.assertEqual((r.skipped, r.net, r.growth, r.release), (1, 0, 0, 0))
            self.assertTrue(r.warnings)

    def test_old_parent_failure_does_not_hide_current_errors(self):
        old = folder("R", folder("R/A", error="denied"))
        new = folder("R", folder("R/A", file("R/A/ok", 9),
                                 folder("R/A/B", file("R/A/B/f", 0, error="gone")),
                                 folder("R/A/C", error="denied")))
        r = analyze(old, new)
        self.assertEqual((r.net, r.skipped, r.current_errors), (0, 1, 2))
        self.assertEqual(analyze(old, folder("R", folder("R/A"))).current_errors, 0)

    def test_shared_incremental_branch_retains_errors(self):
        branch = folder("R/A", folder("R/A/sub", file("R/A/sub/x", 0, error="gone")))
        r = analyze(folder("R", branch), folder("R", branch, file("R/b", 15)))
        self.assertEqual((r.growth, r.skipped, r.current_errors), (15, 1, 1))
        self.assertIn("R/A/sub/x", r.warnings[0])

    @patch("dmd.analysis._WINDOWS", True)
    def test_case_only_change_has_no_artificial_release(self):
        old = folder("R", folder("R/A", file("R/A/File", 12)))
        new = folder("R", folder("R/a", file("R/a/file", 14)))
        r = analyze(old, new)
        self.assertEqual((r.growth, r.release), (2, 0))
        self.assertEqual(r.rows[0].files[0].path, "R/a/file")

    @patch("dmd.analysis._WINDOWS", True)
    def test_exact_name_wins_before_case_fallback(self):
        old = folder("R", file("R/a", 12))
        new = folder("R", file("R/A", 7), file("R/a", 12))
        self.assertEqual([(f.path, f.delta) for f in analyze(old, new).rows[0].files],
                         [("R/A", 7)])
        a = folder("R", file("R/AB", 3), file("R/ab", 8))
        b = folder("R", file("R/Ab", 2))
        for before, after, expected in ((a, b, (2, 11)), (b, a, (11, 2))):
            r = analyze(before, after)
            self.assertEqual((r.growth, r.release), expected)

    @patch("dmd.analysis._WINDOWS", False)
    def test_other_platforms_match_case_exactly(self):
        r = analyze(folder("R", file("R/a", 12)), folder("R", file("R/A", 12)))
        self.assertEqual((r.growth, r.release), (12, 12))

    @patch("dmd.analysis._WINDOWS", True)
    def test_invalid_creation_times_do_not_confirm_moves(self):
        for timestamp in (None, [], "bad", math.nan, -1, 101):
            old = folder("R", file("R/x", 10, timestamp, file_id="1:2"))
            new = folder("R", file("R/y", 15, timestamp, file_id="1:2"))
            r = analyze(old, new, now=100, detect_moves=True)
            self.assertEqual((r.moves, r.growth, r.release), ([], 15, 10))

    def test_rename_does_not_inflate_positive_growth(self):
        old = folder("R", file("R/x", 15, file_id="1:1"))
        new = folder("R", folder("R/B", file("R/B/y", 20, file_id="1:1")))
        r = analyze(old, new, detect_moves=True)
        self.assertEqual((len(r.moves), r.growth, r.release), (1, 5, 0))
        self.assertEqual((r.rows[0].path, r.rows[0].net), ("R/B", 5))
        self.assertEqual(analyze(old, new).growth, 20)

    def test_conservation_ranking_and_thresholds(self):
        rng = random.Random(2026)

        def build():
            return folder("R", *(folder(f"R/{i}", *[file(f"R/{i}/{j}", rng.randrange(1000))
                                                   for j in range(rng.randrange(20))])
                                 for i in range(30)))
        for _ in range(20):
            a, b = build(), build()
            r = analyze(a, b, topn=50)
            self.assertEqual(r.net, b["R"]["size"] - a["R"]["size"])
            limited = analyze(a, b, topn=3, minsize=200, files=1)
            self.assertEqual((r.growth, r.release), (limited.growth, limited.release))
            self.assertEqual([(x.path, x.net) for x in r.rows if x.net >= 200][:3],
                             [(x.path, x.net) for x in limited.rows])

    def test_bad_input(self):
        with self.assertRaises(ValueError):
            analyze(folder("other"), folder("R"))
        token = threading.Event()
        token.set()
        with self.assertRaises(ScanCancelled):
            analyze(None, folder("R"), cancel=token)

    def test_legacy_change_tree_direct_totals(self):
        from dmd.directory_usage_tracker import DirectoryUsageTracker as Tracker
        a = folder("R", folder("R/x", file("R/x/gone", 55)))
        b = folder("R", file("R/x", 7), folder("R/y", file("R/y/new", 6)))
        changes = Tracker.get_change_folders_tree(a, b, "R")
        self.assertEqual(Tracker.get_top_n_memory_consuming_folders("R", changes, 5, 0),
                         [{"R": 7}, {"R/y": 6}])
