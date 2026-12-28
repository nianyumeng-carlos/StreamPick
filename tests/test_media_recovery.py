"""Local recovery tests. No live service or user media."""
import io
import shutil
import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from stream_pick.config import GlobalSettings, RoomConfig
from stream_pick.recorder import RecorderSession, SegmentOutcome, _has_decoded_frame
from tests.test_empty_retry import fake_room


class MediaRecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.info = fake_room()
        self.manager = Mock()
        self.manager.get_settings.return_value = GlobalSettings(reconnect_delay=3, min_free_mb=0)
        self.manager.get_room.return_value = RoomConfig(room_id="1")
        self.manager.record_root.return_value = self.root
        self.manager.client.return_value.fetch_room.return_value = self.info
        self.manager.ffmpeg_path.return_value = Path("ffmpeg")
        self.session = RecorderSession(self.manager, "1", self.info)
        self.session._index = Mock()

    def test_header_or_corruption_rotates_even_after_30s_and_throttles(self):
        routes, delays = [], []

        def record(candidate, path, *_):
            routes.append(candidate.line.cdn)
            path.write_bytes(b"bad")
            reason = "end" if len(routes) % 2 else "stalled"
            return SegmentOutcome(outcome=reason, size=3, runtime=35, unverified=True)

        def wait(delay):
            delays.append(delay)
            return len(routes) == 12

        self.session._record_media = record
        self.session._wait_or_stop = wait
        with self.assertLogs("stream_pick", "DEBUG") as logs:
            self.session._capture()
        self.assertEqual(routes, ["A", "B"] * 6)
        self.assertEqual(delays, [6, 12] + [24] * 10)
        warnings = [s for s in logs.output if s.startswith("WARNING:")]
        self.assertEqual(len(warnings), 2)
        self.assertTrue(all("未确认" in s for s in warnings))
        self.assertFalse(any("已保存" in s for s in logs.output))
        self.assertEqual(self.session._completed_segments, [])
        self.session._index.assert_not_called()
        self.manager.record_segment.assert_not_called()

    def capture_file(self, path):
        proc = Mock(stderr=io.BytesIO(b"out_time_us=35000000\nCookie: QA_PRIVATE\n"))
        proc.poll.return_value = 0
        candidate = SimpleNamespace(line=self.info.lines[0], scheme="file", url="local")
        with patch("stream_pick.recorder.subprocess.Popen", return_value=proc):
            result = self.session._record_media(candidate, path, self.info, None, datetime.now(),
                                                1, "QA", self.manager.get_settings())
        self.assertNotIn("QA_PRIVATE", str(result.stderr_tail))
        self.manager.emit.assert_not_called()
        self.assertFalse(result.has_media)
        return result

    def test_timeout_retains_unverified_stop_without_start_event(self):
        path = self.root / "试验.flv"
        path.write_bytes(b"original")
        self.session._stop_event.set()
        with patch("stream_pick.recorder.subprocess.run", side_effect=subprocess.TimeoutExpired("ffmpeg", 3)):
            result = self.capture_file(path)
        self.assertTrue(result.unverified)
        self.assertEqual(result.outcome, "stop")
        self.assertEqual(result.size, 8)
        self.assertEqual(path.read_bytes(), b"original")

    def test_stat_error_does_not_delete_recording(self):
        path = self.root / "a.flv"
        path.write_bytes(b"original")
        with patch.object(Path, "stat", side_effect=PermissionError):
            self.assertTrue(self.capture_file(path).unverified)
        self.assertEqual(path.read_bytes(), b"original")

    def test_only_framecrc_header_is_not_a_frame(self):
        with patch("stream_pick.recorder.subprocess.run",
                   return_value=SimpleNamespace(returncode=0, stdout=b"#tb 0: 1/1000\n#codec_id 0: rawvideo\n")) as check:
            self.assertFalse(_has_decoded_frame("ffmpeg", self.root / "a.flv"))
        self.assertEqual(check.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertTrue(0 < check.call_args.kwargs["timeout"] <= 3)
        cmd = check.call_args.args[0]
        self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_single_frame_and_silent_audio(self):
        ffmpeg = shutil.which("ffmpeg")
        video = ["-i", "color=c=blue:s=160x96:r=10", "-an", "-c:v", "libx264",
                 "-threads", "1", "-bf", "0", "-frames:v", "1"]
        audio = ["-i", "anullsrc=r=44100:cl=mono", "-vn", "-c:a", "aac", "-frames:a", "2"]
        for name, args in [("one.flv", video), ("one.ts", video), ("one.mkv", video), ("silent.flv", audio)]:
            with self.subTest(name=name):
                path = self.root / name
                subprocess.run([ffmpeg, "-nostdin", "-v", "error", "-f", "lavfi", *args, str(path)],
                               check=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                original = path.read_bytes()
                self.assertTrue(_has_decoded_frame(ffmpeg, path))
                self.assertEqual(path.read_bytes(), original)
