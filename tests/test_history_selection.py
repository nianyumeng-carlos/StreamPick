"""Regression tests for history selection while the real Treeview renders in batches."""
from datetime import datetime, timedelta
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from stream_pick.gui.studio import Studio
from stream_pick.gui.theme import setup_theme
from stream_pick.jobs import ExportQueue
from stream_pick.library import Library
from stream_pick.review import Entry


class HistorySelectionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        setup_theme(self.root)
        self.config = self.folder / "qa.json"
        self.config.write_bytes(b"{}")
        self.lib = Library(self.config)
        self.manager = SimpleNamespace(library=self.lib, active_paths=lambda: set(),
                                       ffmpeg_path=lambda: shutil.which("ffmpeg"), record_root=lambda: self.folder)
        self.queue = ExportQueue(self.manager)
        self.page = Studio(self.root, SimpleNamespace(manager=self.manager, enqueue=self.queue.enqueue))
        self.tree = self.page.tree
        self.page._local_files = Mock(return_value=())
        self.page.rows = [dict(path=str(self.folder / f"QA_{i}.mp4"), name="A", room="1",
                               started=(datetime(2026, 1, 5) - timedelta(days=i//25)).timestamp(),
                               stamp=1, size=1, duration=2, favorite=0, marked=False, feedback="")
                          for i in range(301)]
        self.page.entries = list(map(Entry.from_row, self.page.rows))
        self.page._filter()
        self.finish()
        self.tree.selection_set("0", "300")

    def finish(self):
        deadline = time.monotonic()+6
        while self.page.busy or self.page._render_timer is not None:
            self.assertLess(time.monotonic(), deadline, self.page.note.cget("text"))
            self.root.update()
            time.sleep(.003)
        self.root.update()

    def test_rapid_search_preserves_cross_day_pair(self):
        self.page.query.set("q")
        self.page.query.set("qa")
        self.finish()
        self.assertEqual(self.tree.selection(), ("0", "300"))

    def test_partial_selection_is_not_a_day(self):
        with patch.object(self.page, "start_collection") as submit:
            self.page.query.set("q")
            self.page.combine.invoke()
            self.page._compile()
            submit.assert_not_called()
            self.page._local_files.assert_not_called()
            self.page.query.set("QA_0.")
            self.finish()
            self.assertEqual(self.tree.selection(), ())
            self.page.combine.invoke()
            self.page._local_files.assert_called_once()
            submit.assert_not_called()
            self.tree.selection_set("0")
            self.root.update()
            self.assertEqual(self.page.combine.cget("text"), "同日合集")
            self.page.combine.invoke()
            self.assertEqual(len(submit.call_args.args[0]), 25)

    def test_user_reselection_wins_and_stale_batch_does_nothing(self):
        self.page.query.set("q")
        stale = self.page._render_generation
        self.tree.selection_set("7")
        self.page.query.set("qa")
        token = self.page._render_timer
        self.page._render_batch(150, stale)
        self.assertEqual(self.page._render_timer, token)
        self.finish()
        self.assertEqual(self.tree.selection(), ("7",))
        self.tree.selection_set("0", "300")
        self.page.query.set("q")
        self.tree.selection_remove(*self.tree.selection())
        self.finish()
        self.assertEqual(self.tree.selection(), ())

    def test_refresh_uses_latest_choice_by_path(self):
        callbacks = []
        with patch.object(self.page, "_run", side_effect=lambda title, work, show: callbacks.append(show)):
            self.page.refresh()
        self.tree.selection_set("7")
        rows = list(reversed(self.page.rows))
        callbacks[0]((rows, list(map(Entry.from_row, rows)), 0))
        self.finish()
        self.assertEqual(self.tree.selection(), ("293",))

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "requires FFmpeg")
    def test_queue_stores_only_two_selected_files(self):
        paths = [Path(self.page.rows[i]["path"]) for i in (0, 300)]
        subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                        "color=cyan:s=96x64:r=5:d=2", "-an", "-c:v", "libx264", "-threads", "1", str(paths[0])],
                       check=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        shutil.copyfile(*paths)
        for i, p in zip((0, 300), paths):
            self.page.rows[i].update(stamp=p.stat().st_mtime_ns, size=p.stat().st_size)
        previous = self.folder / "existing.mp4"
        previous.write_bytes(b"old fixture")
        hashes = {p: hashlib.sha256(p.read_bytes()).digest() for p in [*paths, previous, self.config]}
        self.page.query.set("q")
        self.page.query.set("qa")
        self.finish()
        self.assertEqual(self.tree.selection(), ("0", "300"))
        self.page.combine.invoke()
        self.finish()
        self.assertIsNotNone(self.page.collection, self.page.note.cget("text"))
        self.page.collection.enqueue.invoke()
        saved = ExportQueue(self.manager)
        self.assertEqual(saved.pending, 1)
        # The library is newest first. Compilation prepares the clips in chronological order.
        self.assertEqual([Path(r["path"]) for r in saved.jobs[0].plan.rows], paths[::-1])
        saved.stop(saved.jobs[0])
        self.assertEqual(ExportQueue(self.manager).jobs[0].state, "cancelled")
        for p, expected in hashes.items():
            self.assertEqual(hashlib.sha256(p.read_bytes()).digest(), expected)
