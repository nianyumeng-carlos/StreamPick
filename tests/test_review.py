"""Offline regressions for 2.0. Never connect to a live room."""
import sqlite3
import tempfile
import threading
import time
import tkinter as tk
import unittest
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from stream_pick import schedule
from stream_pick.config import AppConfig, RoomConfig, save_config, load_config
from stream_pick.gui.app import StreamPickApp
from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library
from stream_pick.manager import RoomWorker, RecorderManager
from stream_pick.models import RoomInfo
from stream_pick.recorder import RecorderSession
from stream_pick.review import catalog, pin_ranges, Entry
from stream_pick.timeline import Timeline
from tests import close_logging


class TimelineTests(unittest.TestCase):
    def test_center_clamp_and_follow_long_media(self):
        view = Timeline(7200)
        view.zoom(128, 3700)
        self.assertEqual(view.at(.5), 3700)
        view.follow(0)
        self.assertEqual(view.at(0), 0)
        view.zoom(512, 7199.8)
        self.assertEqual(view.at(0), 7198)
        self.assertEqual(view.at(1), 7200)
        view.zoom(0, 7199)
        self.assertEqual((view.start, view.span), (0, 7200))

    def test_visible_score_bins_only(self):
        view = Timeline(20)
        view.zoom(2, 10)
        values = [(1, 94, 0), (5, 55, 1), (7, 33, 0), (11, 24, 0), (15, 72, 0), (15.1, 98, 0)]
        self.assertEqual(view.scores(values, 2), [33, 72])


class Windows(unittest.TestCase):
    def test_midnight_and_half_open_boundaries(self):
        text = "9:00-11:15， 20:00–02:00"
        for hour, minute, yes in [(0, 0, True), (1, 59, True), (2, 0, False), (8, 59, False),
                                  (9, 0, True), (11, 15, False), (20, 0, True), (23, 59, True)]:
            self.assertEqual(schedule.allowed(text, datetime(2026, 1, 1, hour, minute)), yes)
        self.assertTrue(schedule.allowed(""))
        self.assertTrue(schedule.allowed(" "))

    def test_invalid_values_do_not_turn_on_all_day_recording(self):
        for value in ("ab", "12:00-12:00", "00:00-25:00", "01:65-02:00", "12:00-13:00,"):
            self.assertRaises(ValueError, schedule.windows, value)
            self.assertFalse(schedule.allowed(value))

    def test_auto_capture_and_detection_stop_but_manual_capture_keeps_running(self):
        cfg = RoomConfig("7", record_mode="dance", schedule="01:00-02:00")
        info = RoomInfo("7", status="live", lines=[Mock()])
        worker = RoomWorker(Mock(get_room=Mock(return_value=cfg)), "7")
        worker.info = info
        worker._session = Mock()
        with patch("stream_pick.schedule.allowed", return_value=False):
            self.assertFalse(worker._should_watch(cfg, info))
            self.assertFalse(worker._should_start(cfg, info))
            worker._reconcile()
            worker._session.request_stop.assert_called_once_with("schedule_end")
            worker._session.request_stop.reset_mock()
            worker.manual_force = worker._session_started_manual = True
            self.assertTrue(worker._should_start(cfg, info))
            worker._reconcile()
            worker._session.request_stop.assert_not_called()

    def test_room_update_is_atomic_and_keeps_custom_tail(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"demo.json"
            save_config(path, AppConfig(rooms=[RoomConfig("7", dance_stop_seconds=300)]))
            manager = RecorderManager(path, monitor=False)
            try:
                manager.update_room("7", time_window="19:00-01:00")
                before = path.read_bytes()
                self.assertRaises(ValueError, manager.update_room, "7", auto_record=False, time_window="bad")
                self.assertEqual(before, path.read_bytes())
                room = load_config(path).room("7")
                self.assertEqual((room.schedule, room.dance_stop_seconds), ("19:00-01:00", 300))
            finally:
                manager.shutdown()


class TempLibrary(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.config = self.root / "config.json"
        self.lib = Library(self.config)
        self.manager = NS(library=self.lib, active_paths=set)

    def fixture(self, name, room="7", start="2026-12-22 22:00"):
        path = self.root / name
        path.write_bytes(b"demo")
        stamp = datetime.strptime(start, "%Y-%m-%d %H:%M").timestamp()
        self.lib.record(path, room, "同名", 40, [], "normal", started=stamp)
        return path

    def test_migrate_existing_library_and_preserve_manual_metadata(self):
        db = sqlite3.connect(self.lib.db)
        db.execute("""CREATE TABLE recordings (path TEXT PRIMARY KEY,stamp INTEGER,size INTEGER,
            room TEXT,name TEXT,duration REAL,samples TEXT,edits TEXT,favorite INTEGER DEFAULT 0,
            feedback TEXT DEFAULT '',sensitivity TEXT DEFAULT 'normal')""")
        path = self.root / "旧录播.mp4"
        path.write_bytes(b"demo")
        db.execute("INSERT INTO recordings VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (str(path), path.stat().st_mtime_ns, 4, "7", "旧", 42, None, "[[1,2]]", 1, "聊天", "low"))
        db.commit()
        db.close()
        item = self.lib.item(path)
        self.assertEqual(item["edits"], [[1, 2]])
        self.assertEqual(item["pins"], [])
        self.assertEqual((item["feedback"], item["favorite"], item["sensitivity"]), ("聊天", 1, "low"))
        with self.lib.connect() as db:
            plan = db.execute("EXPLAIN QUERY PLAN SELECT path FROM recordings WHERE room='7' ORDER BY stamp DESC")
            self.assertIn("by_room", str([r["detail"] for r in plan]))

    def test_daily_groups_timestamps_platform_pre_roll_active_and_missing(self):
        a = self.fixture("晚舞.mp4")
        b = self.fixture("早舞.mp4", start="2026-12-22 09:00")
        self.fixture("异平台.mp4", "douyu:7")
        self.fixture("旁录-预录.ts")
        self.fixture("已移动.mp4").unlink()
        self.fixture("跨天.mp4", start="2026-12-23 00:02")
        self.fixture("未知.mp4", "")
        self.fixture("未知2.mp4", "")
        busy = self.fixture("工作中.mp4")
        days = catalog(self.lib.rows(), {busy})
        self.assertEqual(len(days), 2)
        day = days[date(2026, 12, 22)]
        self.assertEqual(len(day), 4)
        self.assertEqual([e.row["path"] for e in day[0].entries], [str(b), str(a)])
        self.assertEqual(day[0].seconds, 80)

    def test_pin_roundtrip_filter_and_replaced_file(self):
        path = self.fixture("练习.mp4")
        item = self.lib.item(path)
        self.lib.change(item, pins=[[15., "转身"]])
        self.lib.scan(self.root)
        self.assertEqual(self.lib.item(path)["pins"], [[15, "转身"]])
        self.assertTrue(Entry.from_row(self.lib.rows()[0]).matches("2026-12", "有打点", date.today()))
        self.lib.change(item, pins=[])
        self.assertFalse(self.lib.rows()[0]["pinned"])
        self.lib.change(item, pins=[[12., "副歌"]])
        path.write_bytes(b"replacement")
        self.assertRaises(ValueError, self.lib.change, item, pins=[])
        self.assertEqual(self.lib.item(path)["pins"], [])

    def test_pins_clip_at_bounds_and_append_without_duplicate_content(self):
        pins = [(1., ""), (15., ""), (28., "")]
        self.assertEqual(pin_ranges(pins, 30, 5, 5, [(5., 8.)]), [(0., 8.), (10., 20.), (23., 30.)])
        self.assertRaises(ValueError, pin_ranges, pins, 30, -1, 5)
        self.assertRaises(ValueError, pin_ranges, pins, 30, 0, 0)

    def test_media_clock_not_wall_clock_and_no_pins_between_segments(self):
        session = RecorderSession(self.manager, "7", RoomInfo("7"))
        self.assertRaises(ValueError, session.pin)
        session._mark_current(_current_path=self.root/"test.ts", _phase="recording")
        session._progress(2.7)
        self.assertEqual(session.pin(), 2.7)
        session._progress(2.8)
        session.pin()
        self.assertEqual(len(session._pins), 1)
        session._progress(4.15)
        session.pin()
        self.assertEqual(session.snapshot()["pin_count"], 2)
        session._mark_current(_phase="reconnecting")
        self.assertRaises(ValueError, session.pin)

    def plans(self):
        self.fixture("first.mp4")
        self.fixture("second.mp4")
        rows = self.lib.rows()
        return [Plan(rows, str(self.root), title) for title in ("A", "B")]

    def test_queue_duplicate_and_invalid_batch_rollback(self):
        q = ExportQueue(self.manager)
        a, b = self.plans()
        self.assertRaises(ValueError, q.enqueue, [a, Plan([], "", "")])
        self.assertEqual(ExportQueue(self.manager).pending, 0)
        self.assertEqual(q.enqueue([a, b, a]), 2)
        self.assertEqual(q.enqueue([b]), 0)

    def test_queue_manual_recovery_after_exit(self):
        q = ExportQueue(self.manager)
        q.enqueue(self.plans())
        q._change(q.jobs[0], "running")
        saved = ExportQueue(self.manager)
        saved.tick()
        self.assertTrue(saved.paused)
        self.assertIsNone(saved.current)
        self.assertEqual([j.state for j in saved.jobs], ["interrupted", "waiting"])
        saved.retry(saved.jobs[0])
        self.assertEqual(saved.pending, 2)
        saved.stop(saved.jobs[0])
        saved.forget(saved.jobs[0])
        self.assertEqual(ExportQueue(self.manager).pending, 1)

    def test_failed_task_does_not_block_next_retry_and_forget_keeps_files(self):
        q = ExportQueue(self.manager)
        q.enqueue(self.plans())
        target = self.root / "completed.mp4"
        target.touch()
        with patch.object(Plan, "execute", side_effect=[ValueError("bad"), target, target]):
            for _ in range(2):
                q.tick()
                q.thread.join(2)
            q.tick()
            self.assertEqual([j.state for j in q.jobs], ["failed", "done"])
            q.retry(q.jobs[0])
            q.tick()
            q.thread.join(2)
            q.tick()
            self.assertEqual(q.jobs[0].state, "done")
            q.forget(q.jobs[0])
            self.assertTrue(target.exists())

    def test_serial_worker_pause_and_cancel(self):
        q = ExportQueue(self.manager)
        q.enqueue(self.plans())
        entered = threading.Event()
        def process(manager, cancel, report):
            entered.set()
            cancel.wait(2)
            raise InterruptedError("已取消")
        with patch.object(Plan, "execute", side_effect=process) as run:
            q.tick()
            self.assertTrue(entered.wait(1))
            q.tick()
            q.tick()
            self.assertEqual(run.call_count, 1)
            self.assertRaises(ValueError, q.forget, q.current)
            q.shutdown()
        self.assertEqual([j.state for j in q.jobs], ["cancelled", "waiting"])

    def test_review_gui_select_export_and_pin(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        root.withdraw()
        self.addCleanup(root.destroy)
        self.addCleanup(close_logging)
        a = self.fixture("1.mp4")
        self.fixture("2.mp4")
        self.lib.change(self.lib.item(a), feedback="聊天")
        with patch.object(StreamPickApp, "_finalize_startup"), patch.object(StreamPickApp, "_create_tray") as tray, \
                patch("stream_pick.gui.app.migrate_legacy_launch_entry") as migrate, \
                patch("stream_pick.clips.preview", return_value=None), \
                patch("stream_pick.gui.studio.probe", return_value={"video": True, "duration": 40}):
            app = StreamPickApp(root, self.config, preview=True)
            self.addCleanup(app.shutdown)
            app.exports.paused = True
            tray.assert_not_called()
            migrate.assert_not_called()
            view = app.review
            def settle():
                end = time.monotonic()+5
                root.update()
                while (view.loading or view.decoding or app.studio.busy) and time.monotonic() < end:
                    root.update()
                    time.sleep(.01)
                root.update()
            with patch.object(app.manager, "ffmpeg_path", return_value=Path("ffmpeg")):
                settle()
                self.assertEqual(view.checked, {0, 1})
                view._clean()
                self.assertEqual(view.checked, {1})
                app._toggle_theme()
                view._all()
                view._quick()
                self.assertEqual(app._current_page, "jobs")
                self.assertEqual(app.exports.pending, 1)
                app.select_page("review")
                settle()
                view._cut()
                settle()
                app.studio._seek(9)
                app.studio._zoom(4)
                self.assertEqual(app.studio.view.span, 10)
                app._pin()
                app.studio._pins_to_ranges(5)
                self.assertEqual(app.studio.ranges, [(4., 14.)])
                self.assertEqual(self.lib.item(a)["pins"], [[9., ""]])
                app.studio._undo()
                self.assertEqual(app.studio.ranges, [])
