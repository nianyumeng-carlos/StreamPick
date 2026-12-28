"""Offline recording decisions. No live streams, no FFmpeg processes."""
import sqlite3
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import patch

from stream_pick.config import GlobalSettings, RoomConfig
from stream_pick.dance import DanceReading, DanceWatcher
from stream_pick.library import Library
from stream_pick.manager import RoomWorker
from stream_pick.models import RoomInfo
from stream_pick.recorder import RecorderSession
from stream_pick.start_reason import UNKNOWN, dance_code, describe


class StartReasonTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.cfg = RoomConfig("123", record_mode="dance")
        self.settings = GlobalSettings(dance_start_seconds=2)
        self.info = RoomInfo("123", status="live", lines=[object()], streamer="demo")
        self.lib = Library(self.root / "isolated.json")
        self.manager = NS(get_room=lambda _: self.cfg, get_settings=lambda: self.settings,
                          ffmpeg_path=lambda: Path("dummy"), library=self.lib,
                          _make_session=lambda rid, info: RecorderSession(self.manager, rid, info))
        self.worker = RoomWorker(self.manager, "123", self.info)
        self.watcher = DanceWatcher(self.manager, "123", self.info,
                                    lambda r: self.worker._on_dance_update(self.watcher, r))
        self.worker._dance_watcher = self.watcher
        self.watcher.is_alive = lambda: True
        for method in ("start", "is_alive"):
            mock = patch.object(RecorderSession, method, return_value=True)
            mock.start()
            self.addCleanup(mock.stop)

    def event(self, t, score, connected=True, loop=False):
        detector = NS(reading=lambda _: DanceReading(score=score, reason="QA_PRIVATE", loop_detected=loop))
        reading = self.watcher._make_gate_reading(detector, t, connected)
        self.watcher._publish(reading, connected)

    def index(self, name):
        path = self.root / (name + ".flv")
        path.write_bytes(b"synthetic")
        self.worker._session._index(NS(path=path, duration=1, samples=[], sensitivity="low",
                                       pins=[], started_at=time.time()))
        return path

    def test_opening_survives_queued_tail_and_setting_change(self):
        self.event(1, .6)
        self.worker._process_dance_results()
        self.worker._reconcile()
        self.assertIsNone(self.worker._session)
        self.event(3, .81)
        self.cfg.dance_sensitivity = "low"
        self.event(4, .02)
        self.event(5, 0, connected=False)
        self.worker._process_dance_results()
        self.worker._reconcile()
        self.index("a")
        self.worker._command_start({})
        self.index("b")
        rows = Library(self.root / "isolated.json").rows()
        self.assertEqual(len(rows), 2)
        for row in rows:
            self.assertEqual(row["start_reason"], dance_code((.81, .54, 2)))
            self.assertNotIn("QA_PRIVATE", str(row))

    def test_loop_clears_opening_and_stale_watcher_ignored(self):
        self.event(1, .7)
        self.event(3, .8)
        self.event(4, .9, loop=True)
        self.worker._on_dance_update(object(), {"dancing": True})
        self.worker._process_dance_results()
        self.worker._reconcile()
        self.assertIsNone(self.worker._session)
        self.event(5, .7)
        self.event(7, .76)
        self.worker._process_dance_results()
        self.worker._reconcile()
        self.assertEqual(self.worker._session.start_reason, dance_code((.76, .54, 2)))

    def test_manual_then_persistent_override(self):
        self.cfg.auto_record = False
        self.worker.post_command("start_manual")
        self.worker._process_commands()
        self.assertEqual(self.worker._session.start_reason, "manual")
        self.worker._handle_session_finished(self.worker._session)
        self.worker._next_session_attempt = 0
        self.worker._reconcile()
        self.assertEqual(self.worker._session.start_reason, "force")

    def test_batch(self):
        self.worker.post_command("start_manual", {"quiet": True, "batch": True})
        self.worker._process_commands()
        self.assertEqual(self.worker._session.start_reason, "batch")

    def test_always_and_replay(self):
        self.cfg.record_mode = "always"
        self.worker._reconcile()
        self.assertEqual(self.worker._session.start_reason, "auto")
        self.worker._handle_session_finished(self.worker._session)
        self.worker._next_session_attempt = 0
        self.info.status = "replay"
        self.worker._reconcile()
        self.assertIsNone(self.worker._session)
        self.cfg.record_replay = True
        self.worker._reconcile()
        self.assertEqual(self.worker._session.start_reason, "replay")

    def save(self, i, code, lib=None):
        path = self.root / f"fixture-{i}.flv"
        path.write_bytes(b"x")
        (lib or self.lib).record(path, "123", "demo", 2, [], "normal", start_reason=code)
        return path

    def test_unknown_and_malformed(self):
        for i, code in enumerate((None, b"manual", 123, "QA_PRIVATE", "d1|nan|0.5|2",
                                  "d1|0.1|0.9|3", "manual " + "x" * 300)):
            self.assertEqual(describe(code), UNKNOWN)
            self.save(i, code)
        self.assertTrue(all(r["start_reason"] is None for r in self.lib.rows()))
        self.assertIn("未知", describe(dance_code(None)))

    def test_rescan_replacement(self):
        path = self.save(1, "manual")
        row = self.lib.item(path)
        self.lib.change(row, favorite=1)
        self.assertEqual(self.lib.item(path)["start_reason"], "manual")
        path.write_bytes(b"new")
        self.assertIsNone(self.lib.item(path)["start_reason"])

    def test_legacy_migration_preserves_favorite_and_edits(self):
        path = self.save(1, None)
        with self.lib.connect() as db:
            db.execute("UPDATE recordings SET favorite=1,edits='[]'")
            db.execute("DROP TRIGGER IF EXISTS reset_source_reason")
            db.execute("ALTER TABLE recordings DROP COLUMN start_reason")
        other = Library(self.root / "isolated.json")
        self.assertEqual(describe(other.rows()[0]["start_reason"]), UNKNOWN)
        item = other.item(path)
        self.assertEqual((item["favorite"], item["edits"]), (1, []))

    def test_metadata_write_denied(self):
        with self.lib.connect() as db:
            db.execute("""CREATE TRIGGER reject_reason BEFORE UPDATE OF start_reason ON recordings
                       WHEN new.start_reason IS NOT NULL BEGIN SELECT RAISE(ABORT,'busy'); END""")
        path = self.save(1, "auto")
        self.assertEqual(self.lib.rows()[0]["start_reason"], None)
        self.assertEqual(path.read_bytes(), b"x")

    def test_concurrent_writers(self):
        def task(i):
            return self.save(i, "force" if i % 2 else "auto", Library(self.root / "isolated.json"))
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(task, range(16)))
        self.assertEqual({r["path"]: r["start_reason"] for r in self.lib.rows()},
                         {str(p): "force" if i % 2 else "auto" for i, p in enumerate(paths)})

    def test_optional_column_denied(self):
        real = sqlite3.connect

        def blocked(*args, **kwargs):
            db = real(*args, **kwargs)
            def authorize(action, table, column, *_):
                if action == sqlite3.SQLITE_ALTER_TABLE or (
                        action == sqlite3.SQLITE_READ and column == "start_reason"):
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK
            db.set_authorizer(authorize)
            return db

        self.save(1, "manual")
        with patch("sqlite3.connect", blocked):
            self.assertIsNone(self.lib.rows()[0]["start_reason"])
        with self.lib.connect() as db:
            db.execute("DROP TRIGGER IF EXISTS reset_source_reason")
            db.execute("ALTER TABLE recordings DROP COLUMN start_reason")
        legacy = Library(self.root / "isolated.json")
        with patch("sqlite3.connect", blocked):
            self.save(2, "force", legacy)
            self.assertEqual([row["start_reason"] for row in legacy.rows()], [None, None])

    def test_legacy_writer_cannot_carry_reason_to_a_replacement(self):
        path = self.save(1, "manual")
        with self.lib.connect() as db:
            db.execute("UPDATE recordings SET favorite=1,edits='[]',duration=4")
            self.assertEqual(db.execute("SELECT start_reason FROM recordings").fetchone()[0], "manual")
            # R13-style source upsert omits the optional column, even on identical stamps.
            db.execute("""INSERT INTO recordings(path, stamp, size, duration)
                       VALUES(?,?,?,2) ON CONFLICT(path) DO UPDATE SET
                       stamp=excluded.stamp,size=excluded.size,duration=excluded.duration""",
                       (str(path), path.stat().st_mtime_ns, path.stat().st_size))
        self.assertIsNone(self.lib.rows()[0]["start_reason"])
        self.save(1, "batch")
        self.assertEqual(self.lib.rows()[0]["start_reason"], "batch")
