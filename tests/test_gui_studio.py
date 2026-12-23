"""Exercise the actual Tk editor with a local synthetic movie."""
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace

from stream_pick.gui.studio import Studio
from stream_pick.gui.theme import setup_theme
from stream_pick.manager import RecorderManager
from tests.test_studio import MEDIA, synthetic


@unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
class StudioGuiTests(unittest.TestCase):
    def pump(self, until):
        deadline = time.monotonic() + 15
        while not until() and time.monotonic() < deadline:
            self.root.update()
            time.sleep(.02)
        self.root.update()
        self.assertTrue(until(), self.page.note.cget("text"))

    def test_history_edit_export(self):
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        self.addCleanup(self.root.destroy)
        self.root.geometry("846x680+3000+3000")
        setup_theme(self.root)
        with tempfile.TemporaryDirectory() as tmp:
            mgr = RecorderManager(Path(tmp) / "config.json", monitor=False)
            path = Path(tmp) / "演示.mp4"
            synthetic(path)
            mgr.library.record(path, "123", "A", 6, [(i/4, 75, 0) for i in range(24)], "normal")
            self.page = page = Studio(self.root, SimpleNamespace(manager=mgr))
            page.pack(fill="both", expand=True)
            page.on_show()
            self.pump(lambda: not page.busy)
            page.tree.selection_set("0")
            page._favorite()
            self.assertTrue(mgr.library.item(path)["favorite"])
            page._selected(page._open)
            self.pump(lambda: not page.busy and not page.preview_busy)
            self.assertTrue(page.item, page.note.cget("text"))
            self.assertEqual(len(page.ranges), 1)
            self.assertGreater(page.thumb.winfo_height(), 80)
            self.assertTrue(page.thumb.cget("image"))
            page.start.set("1.5")
            page.end.set("3.5")
            page._edit("edit")
            self.assertEqual(mgr.library.item(path)["edits"], [[1.5, 3.5]])
            page._seek(2.5)
            page._split()
            self.assertEqual(page.ranges, [(1.5, 2.5), (2.5, 3.5)])
            self.root.update()
            x = 10 + int(2 * (page.timeline.winfo_width() - 20) / page.duration)
            page.timeline.event_generate("<Button-1>", x=x, y=40)
            self.root.update()
            self.assertEqual(page.listing.selection(), ("0",))
            self.assertAlmostEqual(page.cursor, 2, delta=.02)
            page.timeline.event_generate("<B1-Motion>", x=x+20, y=79)
            self.root.update()
            self.assertGreater(page.cursor, 2.1)
            page._toggle_options()
            self.root.update()
            self.assertTrue(page.options.winfo_ismapped())
            self.assertGreater(page.thumb.winfo_height(), 80)
            page._undo()
            self.assertEqual(page.ranges, [(1.5, 3.5)])
            page._export(True)
            self.pump(lambda: not page.busy)
            self.assertEqual(len(list((path.parent / "拾流切片").glob("*.mp4"))), 1, page.note.cget("text"))
            page._back()
            self.pump(lambda: not page.busy and not page.preview_busy)
            self.assertTrue(page.history.winfo_ismapped())
