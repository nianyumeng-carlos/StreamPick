"""Only synthetic temporary files. No user database or network."""
import os
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick.library import Library
from stream_pick.manager import RecorderManager


class PendingMediaTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = self.root / "test.json"
        self.video = self.root / "单帧.flv"
        self.video.write_bytes(b"bad!")
        self.check = Mock(return_value=False)
        self.lib = Library(self.config, verify_pending=self.check)
        self.lib.mark_pending(self.video)

    def test_restart_same_size_same_stamp_repair_and_no_whole_library_probe(self):
        other = self.root / "ordinary.mkv"
        other.write_bytes(b"other")
        self.assertEqual(self.lib.scan(self.root), 1)
        reopened = Library(self.config, verify_pending=self.check)
        self.assertEqual([r["path"] for r in reopened.rows()], [str(other)])
        stamp = self.video.stat().st_mtime_ns
        self.video.write_bytes(b"good")
        os.utime(self.video, ns=(stamp, stamp))
        self.check.side_effect = lambda p: p.read_bytes() == b"good"
        self.assertEqual(reopened.scan(self.root), 0)
        self.assertEqual(len(reopened.rows()), 2)
        reopened.scan(self.root)
        self.assertEqual([c.args[0] for c in self.check.call_args_list], [self.video] * 2)

    def test_active_and_growing_are_deferred(self):
        self.lib.scan(self.root, active=[self.video])
        self.check.assert_not_called()

        def grow(path):
            with path.open("ab") as f:
                f.write(b"new")
            return True

        self.check.side_effect = grow
        self.assertEqual(self.lib.scan(self.root), 1)
        self.assertEqual(self.lib.rows(), [])
        self.assertEqual(self.video.read_bytes(), b"bad!new")

    def test_identity_changed_while_probing(self):
        def swap(path):
            stamp = path.stat().st_mtime_ns
            newer = self.root / "file.tmp"
            newer.write_bytes(b"diff")
            os.utime(newer, ns=(stamp, stamp))
            newer.replace(path)
            return True

        self.check.side_effect = swap
        self.assertEqual(self.lib.scan(self.root), 1)
        self.assertEqual(self.lib.rows(), [])
        self.assertEqual(self.video.read_bytes(), b"diff")

    def test_transient_failure_or_missing_probe_is_retryable(self):
        self.assertEqual(Library(self.config).scan(self.root), 1)
        self.check.side_effect = [PermissionError("busy"), True]
        self.assertEqual(self.lib.scan(self.root), 1)
        self.assertEqual(self.lib.rows(), [])
        self.assertEqual(self.lib.scan(self.root), 0)
        self.assertEqual(len(self.lib.rows()), 1)

    def test_cancel_during_check_does_not_publish(self):
        cancel = threading.Event()
        self.check.side_effect = lambda p, event: event.set() or True
        with self.assertRaises(InterruptedError):
            self.lib.scan(self.root, cancel=cancel)
        self.assertEqual(self.lib.rows(), [])
        self.assertEqual(Library(self.config).scan(self.root), 1)

    def test_new_marker_wins_against_concurrent_scan(self):
        entered, release = threading.Event(), threading.Event()

        def check(path):
            entered.set()
            return release.wait(5)

        self.check.side_effect = check
        with ThreadPoolExecutor(max_workers=1) as executor:
            result = executor.submit(self.lib.scan, self.root)
            try:
                self.assertTrue(entered.wait(3))
                Library(self.config).mark_pending(self.video)
            finally:
                release.set()
            self.assertEqual(result.result(timeout=5), 1)
        self.assertEqual(self.lib.rows(), [])

    def test_verified_refresh_preserves_existing_favorite_and_hides_stale_latest(self):
        self.lib.record(self.video, "A", "", 1, [], "normal")
        item = self.lib.item(self.video)
        self.lib.change(item, favorite=1)
        self.lib.mark_pending(self.video)
        self.assertEqual(self.lib.rows(), [])
        self.assertIsNone(self.lib.latest("A"))
        self.check.return_value = True
        self.lib.scan(self.root)
        self.assertEqual(self.lib.rows()[0]["favorite"], 1)
        self.assertIsNotNone(self.lib.latest("A"))

    def test_malformed_revision_requires_verification(self):
        with self.lib.connect() as db:
            db.execute("UPDATE pending_media SET revision=?", (b"\xff",))
        reopened = Library(self.config, verify_pending=self.check)
        self.assertEqual(reopened.scan(self.root), 1)
        self.assertEqual(reopened.rows(), [])
        self.check.return_value = True
        self.assertEqual(reopened.scan(self.root), 0)
        self.assertEqual(len(reopened.rows()), 1)

    def test_failed_insert_rolls_back_pending_change(self):
        self.check.return_value = True
        with patch.object(self.lib, "_insert", side_effect=sqlite3.OperationalError("busy")):
            with self.assertRaises(sqlite3.OperationalError):
                self.lib.scan(self.root)
        self.assertEqual(Library(self.config).scan(self.root), 1)
        self.assertEqual(self.lib.rows(), [])

    def test_live_path_guard_before_and_after_probe(self):
        manager = Mock()
        manager.active_paths.side_effect = [{self.video}, set(), {self.video}]
        with patch("stream_pick.manager._has_decoded_frame", return_value=True) as probe:
            self.assertFalse(RecorderManager._verify_pending(manager, self.video))
            self.assertFalse(RecorderManager._verify_pending(manager, self.video))
        probe.assert_called_once()

    def test_bad_database_is_reported_without_overwriting(self):
        damaged = Library(self.root / "corrupt.json")
        damaged.db.write_bytes(b"not a sqlite file" * 50)
        before = damaged.db.read_bytes()
        with self.assertRaises(sqlite3.DatabaseError):
            damaged.scan(self.root)
        self.assertEqual(damaged.db.read_bytes(), before)
        self.assertEqual(self.video.read_bytes(), b"bad!")
