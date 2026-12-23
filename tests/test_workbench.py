"""Exercise the native two-pane monitor without any remote rooms or user config."""
import io
import os
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image

from stream_pick.config import GlobalSettings, load_config
from stream_pick.gui.app import StreamPickApp
from stream_pick.gui.artwork import load_cover
from stream_pick.gui.rooms_page import room_status
from stream_pick.gui.theme import DARK, ui
from stream_pick.library import Library
from stream_pick.manager import RecorderManager
from tests import close_logging
from tests.test_gui_rooms import room_data


class WorkbenchTests(unittest.TestCase):
    def test_theme_preference_is_local_and_atomic(self):
        self.assertFalse(GlobalSettings.from_dict({}).dark_mode)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "config.json"
            mgr = RecorderManager(path, monitor=False)
            mgr.set_dark_mode(True)
            self.assertTrue(load_config(path).settings.dark_mode)
            with patch("stream_pick.manager.save_config", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    mgr.set_dark_mode(False)
            self.assertTrue(mgr.get_settings().dark_mode)
            self.assertEqual(mgr.get_settings().dance_stop_seconds, 180)

    def test_latest_is_scoped_to_room_and_excludes_active_or_missing_video(self):
        with tempfile.TemporaryDirectory() as tmp:
            lib = Library(Path(tmp) / "config.json")
            files = [Path(tmp) / f"{i}.mp4" for i in range(4)]
            for i, p in enumerate(files):
                p.write_bytes(b"test")
                os.utime(p, (1000+i, 1000+i))
                lib.record(p, "a" if i < 3 else "b", "测试", 30, [], "normal")
            files[2].unlink()
            self.assertEqual(Path(lib.latest("a", {files[1]})["path"]), files[0])
            self.assertIsNone(lib.latest("a", set(files)))
            self.assertIsNone(lib.latest("unknown"))

    def test_cover_rejects_non_http_and_decodes_limited_thumbnail(self):
        manager = Mock()
        self.assertIsNone(load_cover(manager, "file:///invalid.jpg"))
        manager.client.assert_not_called()
        buf = io.BytesIO()
        Image.new("RGB", (1600, 1200)).save(buf, format="PNG")
        fetch = manager.client.return_value.fetch_bytes
        fetch.return_value = buf.getvalue()
        cover = load_cover(manager, "//example.invalid/cover")
        self.assertEqual(cover.height, 800)
        fetch.assert_called_once_with("https://example.invalid/cover")

    def test_stop_tail_distinct_from_recording(self):
        room = room_data(recording=True)
        self.assertEqual(room_status(room)[0], "录制中")
        room["dance"]["tail_remaining"] = 0
        self.assertEqual(room_status(room)[0], "收尾中")
        room.update(status="merging", is_recording=False)
        self.assertEqual(room_status(room)[0], "合并中")

    def test_monitor_filter_select_theme_and_open_latest(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp, patch.object(StreamPickApp, "_create_tray"), \
                patch.object(StreamPickApp, "_finalize_startup"), \
                patch("stream_pick.gui.app.migrate_legacy_launch_entry"):
            app = StreamPickApp(root, Path(tmp) / "config.json")
            try:
                work = app.rooms_page
                root.geometry("1060x680+3200+3200")
                root.deiconify()
                path = Path(tmp) / "finished.mp4"
                path.write_bytes(b"test")
                app.manager.library.record(path, "huya:2", "乙", 60, [], "normal")
                first = dict(room_data(recording=False), streamer="甲")
                second = dict(room_data(recording=True), room_id="huya:2", streamer="乙",
                              dance_mode=True, dance={"running": True, "tail_remaining": 121})
                snap = dict(app.manager.snapshot(), rooms=[first, second])
                app.manager.snapshot = lambda: snap
                work.apply_snapshot(snap)
                work.query.set("乙")
                self.assertEqual(work.selected_id, "huya:2")
                self.assertIn("02:01", work.detail.signal["text"])
                app._toggle_theme()
                self.assertEqual(ui, DARK)
                self.assertEqual(work.query.get(), "乙")
                work._clear()
                self.assertEqual(work.selected_id, "huya:2")
                app._toggle_theme()
                self.assertNotEqual(ui, DARK)
                end = time.monotonic() + 4
                while not work.latest_path and time.monotonic() < end:
                    root.update()
                    time.sleep(.02)
                with patch.object(app, "open_editor") as open_editor:
                    work.detail.cut.invoke()
                    open_editor.assert_called_once_with(path)
                work._select("huya:1")
                self.assertIsNone(work.latest_path)
                work.query.set("没有匹配")
                self.assertIsNone(work.detail)
                work._clear()
                self.assertEqual(work.selected_id, "huya:1")
            finally:
                app.shutdown()
                close_logging()

    def test_daily_collection_keeps_order_and_returns_from_marking(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        root.withdraw()
        self.addCleanup(root.destroy)
        with tempfile.TemporaryDirectory() as tmp, patch.object(StreamPickApp, "_create_tray"), \
                patch.object(StreamPickApp, "_finalize_startup"), \
                patch("stream_pick.gui.app.migrate_legacy_launch_entry"), \
                patch("stream_pick.gui.studio.clips.preview", return_value=None):
            app = StreamPickApp(root, Path(tmp) / "config.json")
            page = app.studio
            media = dict(video=True, audio=False, duration=30,
                         streams=[dict(codec_type="video", codec_name="h264")])

            def settle():
                end = time.monotonic() + 5
                root.update()
                while page.busy and time.monotonic() < end:
                    root.update()
                    time.sleep(.01)
                root.update()
                self.assertFalse(page.busy, page.note["text"])

            try:
                paths = []
                for i, room in enumerate(("7", "7", "8")):
                    path = Path(tmp) / f"录制-{room}-20261223-{12+i}0000-001-示例.mp4"
                    path.write_bytes(b"dummy")
                    app.manager.library.record(path, room, "示例", 30, [], "normal")
                    paths.append(path)
                app.open_history()
                settle()
                with patch.object(app.manager, "ffmpeg_path", return_value=Path("ffmpeg")), \
                        patch("stream_pick.compilation.probe", return_value=media), \
                        patch("stream_pick.gui.studio.probe", return_value=media):
                    page.tree.selection_set(next(i for i in page.tree.get_children()
                                                if page.rows[int(i)]["room"] == "7"))
                    settle()
                    page.combine.invoke()
                    settle()
                    view = page.collection
                    self.assertEqual([s.path for s in view.sources], paths[:2])
                    view.down.invoke()
                    view.edit.invoke()
                    settle()
                    page._save([(1, 8)])
                    page.back_to_mix.invoke()
                    settle()
                    self.assertEqual([s.path for s in view.sources], paths[1::-1])
                    self.assertEqual(view.sources[1].marks, [(1, 8)])
                    view.mode.current(1)
                    view.mode.event_generate("<<ComboboxSelected>>")
                    settle()
                    self.assertTrue(view.export_button.instate(["disabled"]))
                    app.open_history()
                    settle()
                    page.tree.selection_set(page.tree.get_children())
                    settle()
                    page.combine.invoke()
                    settle()
                    self.assertEqual(len(page.collection.sources), 3)
            finally:
                app.shutdown()
                close_logging()
