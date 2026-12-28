"""Concurrent local writers. No live service or existing media."""
import stat
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick.library import Library
from stream_pick.media import probe


class ConcurrentLibraryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name).resolve()
        self.config = self.root / "preview.json"
        self.path = self.root / "中文 试片.ts"
        self.path.write_bytes(b"mock")
        self.verify = Mock(return_value=True)
        self.library = Library(self.config, verify_pending=self.verify)

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing semantics")
    def test_scan_skips_one_writer_but_not_reader(self):
        other = self.root / "other.mp4"
        other.write_bytes(b"other")
        with self.path.open("ab") as out, other.open("rb"):
            self.library.scan(self.root)
            self.assertEqual([r["path"] for r in self.library.rows()], [str(other)])
            out.write(b"end")
        self.library.scan(self.root)
        self.assertEqual(len(self.library.rows()), 2)
        self.assertEqual(self.path.read_bytes(), b"mockend")

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing semantics")
    def test_pending_writer_is_not_probed_or_released(self):
        self.library.mark_pending(self.path)
        marker, = self.library.pending_items(self.root)
        with self.path.open("ab"):
            result = self.library.retry_one(self.root, marker, set, threading.Event())
            self.assertEqual(result, "active")
            self.assertEqual(self.library.scan(self.root), 1)
            self.verify.assert_not_called()
            self.assertEqual(self.library.pending_items(self.root), [marker])
        self.assertEqual(self.library.retry_one(self.root, marker, set, threading.Event()), "restored")

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing semantics")
    def test_writer_late_in_pending_verification(self):
        self.library.mark_pending(self.path)

        def takeover(*_):
            self.addCleanup(self.path.open("ab").close)
            return True

        self.verify.side_effect = takeover
        marker, = self.library.pending_items(self.root)
        self.assertEqual(self.library.retry_one(self.root, marker, set, threading.Event()), "active")
        self.assertEqual(self.library.pending_items(self.root), [marker])

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing semantics")
    def test_direct_access_fails_before_decoder_or_edit(self):
        item = self.library.item(self.path)
        with self.path.open("ab"), patch("stream_pick.media._run_probe") as run:
            with self.assertRaisesRegex(ValueError, "正在写入"):
                probe(Path("ffmpeg.exe"), self.path)
            with self.assertRaisesRegex(ValueError, "正在写入"):
                self.library.item(self.path)
            with self.assertRaisesRegex(ValueError, "正在写入"):
                self.library.change(item, favorite=True)
            run.assert_not_called()
        self.assertEqual(self.library.item(self.path)["favorite"], 0)

    def test_pending_link_is_rejected_before_handle_check(self):
        self.library.mark_pending(self.path)
        marker, = self.library.pending_items(self.root)
        with patch("stream_pick.library._linked", side_effect=lambda st: stat.S_ISREG(st.st_mode)), \
                patch("stream_pick.library.writer_active") as busy:
            self.assertEqual(self.library.retry_one(self.root, marker, set, threading.Event()), "unavailable")
            busy.assert_not_called()
        self.verify.assert_not_called()

    def test_stale_scan_cannot_erase_recorded_room_or_edits(self):
        # Pause scanner after stat, before the first upsert. A recorder in a
        # different connection finalizes the file and stores room and edits.
        recorder = Library(self.config)
        recorder.rows()
        entered = threading.Event()
        published = threading.Event()
        original = self.library._insert

        def record():
            self.assertTrue(entered.wait(3))
            self.path.write_bytes(b"mock-extended")
            recorder.record(self.path, "A", "fixture", 2, [], "normal")
            recorder.change(recorder.item(self.path), favorite=True, edits=[[0, 1]])
            published.set()

        def paused(*args, **kwargs):
            entered.set()
            published.wait(.4)
            return original(*args, **kwargs)

        with ThreadPoolExecutor(max_workers=1) as pool, patch.object(self.library, "_insert", paused):
            future = pool.submit(record)
            self.library.scan(self.root)
            future.result(timeout=7)
        row, = self.library.rows()
        self.assertEqual((row["room"], row["favorite"], row["marked"]), ("A", 1, 1))
        self.assertEqual(row["size"], self.path.stat().st_size)
