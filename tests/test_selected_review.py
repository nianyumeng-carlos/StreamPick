"""Pending review uses disposable indexes, synthetic files and stub decoders."""
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick.library import Library, PendingItem, pending_directory
from stream_pick.gui.pending import display_name


class SelectedReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name).resolve()
        self.root = self.folder / "media"
        self.root.mkdir()
        self.path = self.root / "one.flv"
        self.path.write_bytes(b"data")
        self.config = self.folder / "test.json"
        self.verify = Mock(return_value=True)
        self.lib = Library(self.config, verify_pending=self.verify)
        self.lib.mark_pending(self.path, "frames")
        self.item, = self.lib.pending_items(self.root)
        self.cancel = threading.Event()

    def retry(self, item=None, active=set):
        return self.lib.retry_one(self.root, item or self.item, active, self.cancel)

    def test_index_list_is_scoped_and_has_no_file_io(self):
        self.lib.mark_pending(self.folder / "outside.flv")
        self.lib.mark_pending(self.root / "ignore.txt")
        with patch.object(Path, "stat", side_effect=AssertionError("media IO")):
            self.assertEqual(self.lib.pending_items(self.root), [self.item])
        self.verify.assert_not_called()
        self.assertEqual(self.item.reason, "frames")

    def test_migrate_r8_and_restrict_reason_codes(self):
        config = self.folder / "legacy.json"
        lib = Library(config)
        con = sqlite3.connect(lib.db)
        try:
            con.execute("CREATE TABLE pending_media(path TEXT PRIMARY KEY,revision TEXT NOT NULL)")
            con.execute("INSERT INTO pending_media VALUES (?,?)", (str(self.path), "old"))
            con.commit()
        finally:
            con.close()
        self.assertEqual(lib.pending_items(self.root)[0].reason, "legacy")
        lib.mark_pending(self.path, "Cookie: QA_PRIVATE")
        self.assertEqual(lib.pending_items(self.root)[0].reason, "unknown")
        for value in ["Cookie=QA_PRIVATE", "https%3A%2F%2FQA_PRIVATE", "token_QA_PRIVATE"]:
            self.assertNotIn("QA_PRIVATE", display_name(value))

    def test_stale_revision_does_not_declare_success(self):
        Library(self.config).mark_pending(self.path)
        self.assertEqual(self.retry(), "changed")
        self.verify.assert_not_called()
        self.assertEqual(self.lib.rows(), [])

    def test_changed_during_verification_remains_pending(self):
        def concurrent(path, stop):
            Library(self.config).mark_pending(path)
            return True
        self.verify.side_effect = concurrent
        self.assertEqual(self.retry(), "changed")
        self.assertEqual(self.lib.rows(), [])

    def test_replaced_during_probe_needs_fresh_check(self):
        def replace(path, stop):
            stamp = path.stat().st_mtime_ns
            replacement = self.root / "temp.test"
            replacement.write_bytes(b"next")
            os.utime(replacement, ns=(stamp, stamp))
            replacement.replace(path)
            return True
        self.verify.side_effect = replace
        self.assertEqual(self.retry(), "changed")
        self.assertEqual(self.lib.rows(), [])
        self.verify.side_effect = None
        self.assertEqual(self.retry(), "restored")
        self.assertEqual(self.path.read_bytes(), b"next")

    def test_locked_active_and_unavailable_paths_can_recover(self):
        self.assertEqual(self.retry(active=lambda: {self.path}), "active")
        self.verify.assert_not_called()
        self.verify.side_effect = [PermissionError("QA_PRIVATE"), None, False, True]
        self.assertEqual(self.retry(), "unavailable")
        self.assertEqual(self.retry(), "unknown")
        self.assertEqual(self.retry(), "frames")
        self.assertEqual(self.lib.rows(), [])
        self.assertEqual(self.retry(), "restored")
        self.assertEqual(len(self.lib.rows()), 1)
        self.assertEqual(self.lib.pending_items(self.root), [])

    def test_missing_path_does_not_create_directory(self):
        path = self.root / "absent" / "gone.flv"
        self.lib.mark_pending(path)
        item = next(i for i in self.lib.pending_items(self.root) if i.path == path)
        self.assertEqual(self.retry(item), "missing")
        self.assertFalse(path.parent.exists())
        self.verify.assert_not_called()

    def test_cancellation_and_index_rollback(self):
        self.verify.side_effect = lambda p, stop: stop.set() or True
        self.assertEqual(self.retry(), "cancelled")
        self.cancel.clear()
        self.verify.side_effect = None
        with patch.object(self.lib, "_insert", side_effect=sqlite3.OperationalError("busy")):
            self.assertEqual(self.retry(), "index")
        self.assertEqual(self.lib.pending_items(self.root), [self.item])
        self.assertEqual(self.lib.rows(), [])

    def test_reject_escape_and_link_before_opening(self):
        for path in [self.root / ".." / "outside.flv", self.folder / "outside.flv"]:
            with self.assertRaises(PermissionError):
                pending_directory(self.root, path)
            self.assertEqual(self.retry(PendingItem(path, "x", "legacy")), "unavailable")
        with patch("stream_pick.library._linked", return_value=True):
            self.assertEqual(self.retry(), "unavailable")
        self.verify.assert_not_called()
