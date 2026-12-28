"""All fault injections target disposable databases and mock input files."""
from contextlib import closing, contextmanager
import hashlib
import json
from pathlib import Path
import sqlite3
import tempfile
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from stream_pick.gui.app import StreamPickApp
from stream_pick.gui.jobs_page import JobsPage
from stream_pick.gui.studio import Studio
from stream_pick.gui.theme import setup_theme
from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library
from stream_pick.review import Entry


@contextmanager
def failed_commit():
    # Force a real rollback after the statement but before committing.
    original = sqlite3.connect
    denied = []

    def connect(*args, **kwargs):
        db = original(*args, **kwargs)

        def auth(action, name, *_):
            if action == sqlite3.SQLITE_TRANSACTION and name == "COMMIT":
                denied.append(name)
                return sqlite3.SQLITE_DENY
            return sqlite3.SQLITE_OK

        db.set_authorizer(auth)
        return db

    with patch("sqlite3.connect", connect):
        yield
    assert denied


class StorageFailureTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = self.root / "库 #1"
        self.folder.mkdir()
        self.cfg = self.folder / "local.json"
        self.cfg.write_bytes(b"{}")
        self.lib = Library(self.cfg)
        self.files = [self.root / n for n in ("qa.mp4", "b.mp4", "old.mp4")]
        for i, path in enumerate(self.files):
            path.write_bytes(b"fixture" + bytes([i]))
        for p in self.files[:2]:
            self.lib.record(p, "1", "QA", 10, [], "normal")
            self.lib.change(self.lib.item(p), edits=[[1., 6.]], pins=[[1., ""]], feedback="正确")
        self.lib.mark_pending(self.files[2], "frames")
        self.manager = SimpleNamespace(library=self.lib, active_paths=set, snapshot=Mock())
        self.q = ExportQueue(self.manager)
        self.a = Plan(self.lib.rows(), str(self.root), "A")
        self.b = Plan(self.lib.rows(), str(self.root), "B")
        self.tk = tk.Tk()
        self.tk.withdraw()
        self.addCleanup(self.tk.destroy)
        setup_theme(self.tk)
        self.errors = []
        self.tk.report_callback_exception = lambda kind, *_: self.errors.append(kind.__name__)
        self.app = SimpleNamespace(manager=self.manager, exports=self.q, root=self.tk,
                                   select_page=Mock(), _tick=Mock(), _quitting=False, _refresh_review_at=0,
                                   _process_tray_actions=Mock(), _drain_events=Mock(),
                                   _job_title=lambda: "jobs", job_link={"text": "jobs"},
                                   _apply_snapshot=Mock(), _last_tick_error=0)
        self.jobs = self.app.jobs_page = JobsPage(self.tk, self.app)
        self.page = Studio(self.tk, self.app)
        self.before = self.snapshot()
        self.hashes = self.hash_files()

    def hash_files(self):
        return [hashlib.sha256(f.read_bytes()).digest() for f in self.files + [self.cfg]]

    def snapshot(self):
        with closing(sqlite3.connect(self.lib.db.as_uri()+"?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
            return [[tuple(r) for r in db.execute("select * from "+k+" order by rowid")]
                    for k in ("recordings", "pending_media", "exports")]

    def tearDown(self):
        self.assertEqual(self.hash_files(), self.hashes)
        self.assertEqual(self.snapshot()[1], self.before[1])
        if self.errors:
            self.assertEqual(self.errors, [])

    def editor(self):
        item = self.lib.item(self.files[0])
        with patch.object(self.page, "_seek"):
            self.page._loaded((dict(duration=10, video=False), item))
        self.page.cursor = 3.

    def tick(self):
        StreamPickApp._tick(self.app)
        self.tk.after_cancel(self.app._tick_after)

    def test_pin_failed_commit_clears_success_and_retries(self):
        self.editor()
        button = next(w for w in self.page.pin_menu.master.winfo_children()
                      if "text" in w.keys() and "F8" in str(w["text"]))
        button.invoke()
        saved = self.snapshot()
        self.page.cursor = 4.
        with failed_commit():
            button.invoke()
        self.assertEqual(self.snapshot(), saved)
        self.assertEqual(len(self.page.item["pins"]), 2)
        self.assertNotIn("已保存", self.page.note["text"])
        self.assertIn("重试", self.page.note["text"])
        button.invoke()
        self.assertEqual(len(self.lib.item(self.files[0])["pins"]), 3)

    def test_locked_split_and_undo(self):
        self.editor()
        with closing(sqlite3.connect(self.lib.db)) as lock:
            lock.execute("BEGIN IMMEDIATE")
            self.page._split()
            self.assertEqual(self.page.ranges, [(1., 6.)])
            self.assertFalse(self.page.undo)
            self.assertEqual(self.snapshot(), self.before)
            lock.rollback()
        self.page._split()
        self.assertEqual(self.lib.item(self.files[0])["edits"], [[1., 3.], [3., 6.]])
        with failed_commit():
            self.page._undo()
        self.assertEqual(len(self.page.undo), 1)
        self.page._undo()
        self.assertEqual(self.lib.item(self.files[0])["edits"], [[1., 6.]])

    def test_feedback_restored_and_favorite_retry(self):
        page = self.page
        page.rows = self.lib.rows()
        page.entries = [Entry.from_row(r) for r in page.rows]
        page._filter()
        page.tree.selection_set("0")
        self.tk.update()
        page.feedback.set("误录")
        with failed_commit():
            page.feedback.event_generate("<<ComboboxSelected>>")
            page._favorite()
        self.assertEqual(self.snapshot(), self.before)
        self.assertFalse(page.rows[0]["favorite"])
        self.assertEqual(page.feedback.get(), "正确")
        page._favorite()
        self.assertTrue(self.lib.rows()[0]["favorite"])

    def test_missing_index_not_recreated(self):
        original = self.lib.db
        offline = self.folder / "offline.sqlite"
        original.rename(offline)
        try:
            with self.assertRaises(sqlite3.Error):
                self.lib.rows()
            self.assertFalse(original.exists())
        finally:
            if not original.exists():
                offline.rename(original)
            else:
                original.rename(self.folder / "unexpected.sqlite")
                offline.rename(original)
        self.assertEqual(self.snapshot(), self.before)

    def test_directory_unavailable_then_recovered(self):
        self.editor()
        offline = self.root / "disconnected"
        assert self.folder.parent == self.root and not offline.exists()
        self.folder.rename(offline)
        try:
            self.page._split()
            self.assertFalse(self.folder.exists())
            self.assertEqual(self.page.ranges, [(1., 6.)])
        finally:
            offline.rename(self.folder)
        self.assertEqual(self.snapshot(), self.before)
        self.page._split()
        self.assertEqual(len(self.lib.item(self.files[0])["edits"]), 2)

    def test_failed_enqueue_and_cancel_retry(self):
        self.jobs.on_show()
        with patch("tkinter.messagebox.showerror") as error, failed_commit():
            StreamPickApp.enqueue(self.app, [self.a, self.b])
        error.assert_called_once()
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.q.jobs, [])
        self.q.enqueue([self.a])
        self.jobs.refresh()
        with patch("tkinter.messagebox.showerror") as error, failed_commit():
            self.jobs.cancel.invoke()
        error.assert_called_once()
        self.assertEqual(self.q.jobs[0].state, "waiting")
        self.assertEqual(self.snapshot()[2][0][2], "waiting")
        self.jobs.cancel.invoke()
        self.assertEqual(ExportQueue(self.manager).jobs[0].state, "cancelled")

    def test_failed_start_can_resume_once(self):
        self.q.enqueue([self.a])
        self.jobs.on_show()
        with patch.object(Plan, "execute", return_value=self.files[-1]) as execute:
            with failed_commit():
                self.tick()
            self.assertTrue(self.q.paused)
            self.assertEqual(self.snapshot()[2][0][2], "waiting")
            execute.assert_not_called()
            self.jobs.pause.invoke()
            self.tick()
            self.assertIsNotNone(self.q.thread)
            self.q.thread.join(2)
            self.tick()
            execute.assert_called_once()
            self.assertEqual(self.snapshot()[2][0][2], "done")

    def test_failed_finish_manual_retry_does_not_repeat_export(self):
        self.q.enqueue([self.a])
        self.jobs.on_show()
        with patch.object(Plan, "execute", return_value=self.files[-1]) as execute:
            self.tick()
            self.q.thread.join(2)
            with failed_commit():
                self.tick()
            self.assertEqual(self.snapshot()[2][0][2], "running")
            self.tick()
            self.assertEqual(self.snapshot()[2][0][2], "running")
            self.jobs.pause.invoke()
            self.tick()
            self.assertFalse(self.q.error)
            self.assertEqual(self.snapshot()[2][0][2], "done")
            execute.assert_called_once()

    def test_stale_cancel_cannot_cancel_reused_id(self):
        self.q.enqueue([self.a])
        self.jobs.on_show()
        with patch("tkinter.messagebox.showerror"), failed_commit():
            self.jobs.cancel.invoke()
        other = ExportQueue(self.manager)
        other.stop(other.jobs[0])
        other.forget(other.jobs[0])
        other.enqueue([self.b])
        self.assertEqual(self.q.jobs[0].id, other.jobs[0].id)
        with patch("tkinter.messagebox.showerror") as error:
            self.jobs.cancel.invoke()
        self.assertEqual(ExportQueue(self.manager).jobs[0].state, "waiting")
        self.assertEqual(ExportQueue(self.manager).jobs[0].plan.name, "B")
        error.assert_called_once()

    def test_stale_edit_after_failure_keeps_other_writer(self):
        self.editor()
        with failed_commit():
            self.page._split()
        other = Library(self.cfg)
        other.change(other.item(self.files[0]), edits=[[2., 8.]])
        self.page._split()
        self.assertEqual(other.item(self.files[0])["edits"], [[2., 8.]])
        self.assertFalse(self.page.undo)
        self.assertIn("重新", self.page.note["text"])

    def test_interleaved_favorite_survives_edit_and_undo(self):
        self.editor()
        other = Library(self.cfg)
        other.change(other.item(self.files[0]), favorite=True)
        self.page._split()
        self.assertEqual(self.lib.item(self.files[0])["edits"], [[1., 3.], [3., 6.]])
        self.page._undo()
        restored = self.lib.item(self.files[0])
        self.assertTrue(restored["favorite"])
        self.assertEqual(restored["edits"], [[1., 6.]])

    def test_stale_transition_to_running_cannot_repeat_cancelled_task(self):
        self.q.enqueue([self.a])
        other = ExportQueue(self.manager)
        other.stop(other.jobs[0])
        with patch.object(Plan, "execute", return_value=self.files[-1]) as execute:
            self.tick()
            if self.q.thread:
                self.q.thread.join(2)
            execute.assert_not_called()
        self.assertEqual(self.snapshot()[2][0][2], "cancelled")

    def test_completed_output_recovery_after_second_denial(self):
        self.q.enqueue([self.a, self.b])
        self.jobs.on_show()
        self.jobs.table.selection_set(str(self.q.jobs[0].id))
        self.assertIs(self.jobs._selected(), self.q.jobs[0])
        with patch.object(Plan, "execute", return_value=self.files[-1]) as execute:
            self.tick()
            self.q.thread.join(2)
            with failed_commit():
                self.tick()
            self.assertEqual(self.jobs.pause["text"], "重试保存")
            self.assertIs(self.jobs._selected(), self.q.current)
            self.assertTrue(self.jobs.cancel.instate(["disabled"]))
            self.jobs.table.selection_set(str(self.q.jobs[1].id))
            self.jobs._selection()
            self.assertTrue(self.jobs.cancel.instate(["!disabled"]))
            self.jobs.pause.invoke()
            with failed_commit():
                self.tick()
            self.assertEqual([r[2] for r in self.snapshot()[2]], ["running", "waiting"])
            self.jobs.pause.invoke()
            self.tick()
            self.assertTrue(self.q.paused)
            self.assertEqual([r[2] for r in self.snapshot()[2]], ["done", "waiting"])
            self.assertEqual(self.snapshot()[2][0][3], str(self.files[-1]))
            execute.assert_called_once()

    def test_stale_forget_does_not_remove_new_job(self):
        self.q.enqueue([self.a])
        self.q.stop(self.q.jobs[0])
        other = ExportQueue(self.manager)
        other.forget(other.jobs[0])
        other.enqueue([self.b])
        other.stop(other.jobs[0])
        self.assertEqual(self.q.jobs[0].id, other.jobs[0].id)
        with self.assertRaises(ValueError):
            self.q.forget(self.q.jobs[0])
        self.assertEqual(ExportQueue(self.manager).jobs[0].plan.name, "B")
