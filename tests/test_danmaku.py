"""Local public-chat fixtures only. No credentials or actual live-room content."""
import hashlib
import shutil
import subprocess
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from stream_pick import clips, compilation, danmaku, huya_chat
from stream_pick.config import GlobalSettings, RoomConfig, load_config
from stream_pick.gui.rooms_page import RoomCard
from stream_pick.gui.theme import setup_theme
from stream_pick.huya_wup import _TarsReader, _TarsWriter
from stream_pick.jobs import Plan
from stream_pick.library import Library
from stream_pick.manager import RecorderManager
from stream_pick.media import HIDDEN, probe
from stream_pick.models import RoomInfo
from stream_pick.recorder import RecorderSession
from tests.test_gui_rooms import room_data
from tests.test_recorder import make_segment
from tests.test_studio import FFMPEG, MEDIA, synthetic


def message(text):
    out = _TarsWriter()
    out.struct_begin(0)
    out.int64(0, 12345)
    out.string(2, "匿名观众")
    out.struct_end()
    out.string(3, text)
    return bytes(out.buf)


def single(text):
    payload = _TarsWriter()
    payload.int32(0, 5)
    payload.int32(1, 1400)
    payload.bytes_(2, message(text))
    return huya_chat.command(7, payload.buf)


def sidecar(path, t, text="这一段真好看"):
    track = path.with_suffix(".ass")
    track.write_text(danmaku.HEADER + danmaku.Flow().line(t, text), encoding="utf-8-sig")
    return danmaku.track_stamp(path)


class Protocol(unittest.TestCase):
    def test_group_uses_presenter_id(self):
        request = _TarsReader(huya_chat.subscribe(123456789))
        self.assertEqual(request._int_value(), 16)
        self.assertIn(b"chat:123456789", request.read_bytes(1))
        self.assertRaises(ValueError, huya_chat.subscribe, 0)

    def test_single_chat_no_sender(self):
        self.assertEqual(huya_chat.decode(single("来啦")), (7, ["来啦"]))

    def test_batch_ignores_gifts_and_notices(self):
        out = _TarsWriter()
        out.string(0, "chat:7")
        out._head(1, 9)
        out.int32(0, 3)
        for uri, text in [(1400, "第一条"), (6111, "提示"), (1400, "第二条")]:
            out.struct_begin(0)
            out.int32(0, uri)
            out.bytes_(1, message(text))
            out.int64(2, 9214567)
            out.struct_end()
        self.assertEqual(huya_chat.decode(huya_chat.command(22, out.buf)), (22, ["第一条", "第二条"]))

    def test_invalid_frames_and_subscription_rejection(self):
        for pkt in (None, "bad", b"\xff", single("A")[:-3], b"B"*4_194_305):
            self.assertFalse(huya_chat.decode(pkt)[1])
        self.assertRaises(ConnectionError, huya_chat.decode, huya_chat.command(17, b"\x00\x01"))

    def test_heartbeat_and_cancel_close_socket(self):
        sock = Mock()
        sock.recv.side_effect = [huya_chat.command(21), huya_chat.command(17, b"\x0c"), single("ok")]
        stop, connected = threading.Event(), Mock()
        info = RoomInfo("7", lines=[NS(presenter_uid=8)])
        with patch("websocket.create_connection", return_value=sock):
            huya_chat.listen(info, "", stop, connected, lambda _: stop.set())
        connected.assert_called_once()
        sock.close.assert_called_once()
        sock.send_binary.assert_any_call(huya_chat.command(20))

    def test_ass_special_chars_do_not_create_overrides_or_lines(self):
        line = danmaku.Flow().line(3661.234, " &lt;哈&gt;{\\pos(0,0)}\\N\nDialogue: 0,\x00")
        self.assertIn("1:01:01.23", line)
        self.assertIn("<哈>", line)
        self.assertNotIn("\\pos", line)
        self.assertNotIn("\\N", line)
        self.assertEqual(line.count("{"), 1)
        self.assertEqual(len(line.splitlines()), 1)
        self.assertEqual(danmaku.clean("\n "), "")


class Recording(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.video = self.root / "示例 '片段', 1.flv"
        self.track = self.video.with_suffix(".ass")
        self.config = self.root / "config.json"
        self.info = RoomInfo("7", streamer="示例")
        self.lib = Library(self.config)

    def test_config_defaults_and_room_isolation(self):
        self.assertFalse(RoomConfig.from_dict({"room_id": "1"}).record_danmaku)
        manager = RecorderManager(self.config, monitor=False)
        self.addCleanup(manager.shutdown)
        manager.add_room(self.info, start_worker=False, record_danmaku=True)
        manager.add_room(RoomInfo("8"), start_worker=False)
        self.assertTrue(load_config(self.config).room("7").record_danmaku)
        self.assertFalse(load_config(self.config).room("8").record_danmaku)
        manager.update_room("7", record_danmaku=False)
        self.assertFalse(load_config(self.config).room("7").record_danmaku)

    def test_toggle_during_capture_and_late_callbacks(self):
        clock = [4.]
        track = danmaku.ChatTrack(self.video, self.info, "", lambda: clock[0])
        calls = []
        ready = threading.Event()
        def fake(info, proxy, stop, joined, receive):
            joined()
            calls.append(receive)
            ready.set()
            stop.wait(5)
        with patch.dict(danmaku.PROVIDERS, huya=fake):
            track.enable(False)
            self.assertFalse(calls)
            self.assertFalse(self.track.exists())
            track.enable(True)
            self.assertTrue(ready.wait(2))
            self.assertEqual(track.state, "已连接")
            calls[0]("弹幕一")
            track.enable(False)
            calls[0]("已关闭")
            ready.clear()
            track.enable(True)
            self.assertTrue(ready.wait(2))
            clock[0] = 10.
            calls[0]("旧连接")
            calls[1]("弹幕二")
            self.assertTrue(track.close())
            calls[1]("结束后")
        body = self.track.read_text(encoding="utf-8-sig")
        self.assertEqual(body.count("Dialogue:"), 2)
        self.assertIn("0:00:04.00", body)
        self.assertIn("0:00:10.00", body)
        self.assertEqual(track.count, 2)

    def test_collision_preserves_other_subtitle(self):
        self.track.write_bytes(b"unrelated")
        track = danmaku.ChatTrack(self.video, self.info, "", lambda: 1)
        def fake(info, proxy, stop, joined, receive):
            receive("hello")
        with patch.dict(danmaku.PROVIDERS, huya=fake):
            track.enable(True)
            self.assertTrue(track.stop.wait(2))
            self.assertIsNone(track.close())
        self.assertEqual(self.track.read_bytes(), b"unrelated")
        self.assertFalse(danmaku.managed(self.track))

    def test_connection_error_never_blocks_stop(self):
        track = danmaku.ChatTrack(self.video, self.info, "", lambda: 1)
        with patch.dict(danmaku.PROVIDERS, huya=Mock(side_effect=TimeoutError())):
            track.enable(True)
            end = time.monotonic()+2
            while track.state != "重连中" and time.monotonic()<end:
                time.sleep(.01)
            self.assertEqual(track.state, "重连中")
            self.assertIsNone(track.close())
            self.assertFalse(self.track.exists())

    def test_changed_track_cannot_be_rendered_or_replaced(self):
        before = sidecar(self.video, 1)
        self.track.write_bytes(b"user-edited")
        self.assertRaises(ValueError, danmaku.stage, self.video, self.root, before)
        danmaku.merge([NS(path=self.video, chat_stamp=before)], [{"duration": 10.}])
        self.assertEqual(self.track.read_bytes(), b"user-edited")

    def test_room_switch_saves_and_shows_count(self):
        try:
            root = tk.Tk()
        except tk.TclError as exc:
            raise unittest.SkipTest(str(exc)) from exc
        self.addCleanup(root.destroy)
        root.withdraw()
        setup_theme(root)
        data = room_data(recording=True)
        data["platform"] = "huya"
        app = Mock()
        card = RoomCard(root, app, data, {})
        self.assertFalse(card.chat_var.get())
        card.chat.invoke()
        app.manager.update_room.assert_called_once_with(data["room_id"], record_danmaku=True)
        data["record_danmaku"] = True
        data["recording"].update(chat_status="已连接", chat_count=3)
        card._pin_time = -100
        card.update(data, {})
        self.assertIn("3 条", card.note["text"])

    @unittest.skipUnless(MEDIA, "requires FFmpeg + ffprobe")
    def test_recording_pipeline_writes_only_after_video_is_live(self):
        info = RoomInfo("7", status="live", streamer="示例", lines=[Mock()])
        manager = Mock()
        manager.record_root.return_value = self.root
        manager.get_room.return_value = RoomConfig("7", record_danmaku=True)
        manager.ffmpeg_path.return_value = FFMPEG
        manager.get_settings.return_value = GlobalSettings(file_format="flv", min_free_mb=0)
        manager.library = self.lib
        session = RecorderSession(manager, "7", info)
        manager.record_segment.side_effect = lambda _: session.request_stop()
        candidate = NS(line=NS(cdn="test", headers={}), scheme="file", url="example")
        got = []
        def fake(info, proxy, stop, joined, receive):
            joined()
            got.append(session.snapshot()["phase"])
            receive("测试同步")
            stop.wait(5)
        def command(ffmpeg, url, path, *args, **kwargs):
            return [str(ffmpeg), "-nostdin", "-v", "error", "-progress", "pipe:2",
                    "-re", "-f", "lavfi", "-i", "testsrc2=s=160x120:d=2", "-c:v", "flv",
                    "-flush_packets", "1", "-y", str(path)]
        with patch.dict(danmaku.PROVIDERS, huya=fake), \
                patch("stream_pick.recorder.build_candidates", return_value=[candidate]), \
                patch("stream_pick.recorder.build_ffmpeg_command", side_effect=command):
            session.start()
            session.join(8)
            if session.is_alive():
                session.request_stop()
                session.join(3)
        self.assertEqual(got, ["recording"])
        result = session._completed_segments[0]
        self.assertTrue(result.chat_stamp)
        body = Path(result.path).with_suffix(".ass").read_text(encoding="utf-8-sig")
        self.assertIn("测试同步", body)
        start = danmaku.seconds(body.split("Dialogue: 0,")[1].split(",")[0])
        self.assertTrue(0 < start <= result.duration + .01)

    @unittest.skipUnless(MEDIA, "requires FFmpeg + ffprobe")
    def test_reconnect_offsets_follow_media_clock(self):
        synthetic(self.video, 2)
        second = self.root / "two.flv"
        shutil.copyfile(self.video, second)
        group = [make_segment(i, "end", str(path)) for i, path in enumerate((self.video, second))]
        for seg in group:
            seg.size = self.video.stat().st_size
            seg.chat_stamp = sidecar(Path(seg.path), .5, f"片段{seg.part}")
        session = RecorderSession(NS(get_settings=GlobalSettings, record_merge=Mock(), library=self.lib),
                                  "7", self.info)
        for part in group:
            part.file_stamp = Path(part.path).stat()
        session._merge_segment_group(group, FFMPEG)
        self.assertFalse(second.exists())
        self.assertFalse(second.with_suffix(".ass").exists())
        lines = [s for s in self.track.read_text(encoding="utf-8-sig").splitlines() if s.startswith("Dialogue:")]
        self.assertEqual(len(lines), 2)
        self.assertAlmostEqual(danmaku.seconds(lines[1].split(",")[1]), 2.5, delta=.15)

    @unittest.skipUnless(MEDIA, "requires FFmpeg + ffprobe")
    def test_overlay_in_clip_and_mixed_queued_compilation(self):
        subprocess.run([str(FFMPEG), "-v", "error", "-f", "lavfi", "-i", "color=c=black:s=640x360:d=4",
                        "-c:v", "libx264", str(self.video)], check=True, creationflags=HIDDEN)
        clean = self.root / "clean.flv"
        shutil.copyfile(self.video, clean)
        sidecar(self.video, 1.7, "Hello StreamPick")
        before = hashlib.sha256(self.video.read_bytes()).digest()
        def peak(video, pos):
            return max(subprocess.check_output([str(FFMPEG), "-v", "error", "-ss", str(pos), "-i",
                       str(video), "-frames:v", "1", "-pix_fmt", "gray", "-f", "rawvideo", "pipe:1"],
                       creationflags=HIDDEN))
        cancel, report = threading.Event(), Mock()
        output = clips.export(FFMPEG, self.video, [(2, 3.8)], cancel, report, burn=True, reserve=0)[0]
        self.assertGreater(peak(output, .8), 110)
        sources = compilation.prepare(FFMPEG, [{"path": p} for p in (self.video, clean)],
                                      self.lib, set, cancel, report)
        sources.sort(key=lambda s:s.path != clean)
        plan = Plan.custom(sources, self.root, "混合弹幕", False, True)
        manager = NS(library=self.lib, active_paths=set, ffmpeg_path=lambda: FFMPEG,
                     get_settings=lambda: NS(min_free_mb=0))
        result = plan.execute(manager, cancel, report)
        self.assertLess(peak(result, 3.), 30)
        self.assertGreater(peak(result, 7.), 110)
        self.assertAlmostEqual(probe(FFMPEG, result)["duration"], 8., delta=.2)
        self.assertEqual(hashlib.sha256(self.video.read_bytes()).digest(), before)
        self.track.write_bytes(b"changed")
        self.assertRaises(ValueError, plan.execute, manager, cancel, report)
