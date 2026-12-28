"""No live streams. Frame verification is bounded and can fail inconclusively."""
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick.config import GlobalSettings, RoomConfig
from stream_pick.recorder import RecorderSession, SegmentOutcome, _has_decoded_frame
from tests.test_empty_retry import fake_room


def result(code, output=b""):
    return subprocess.CompletedProcess(["ffmpeg"], code, output)


class ProbeCompatibilityTests(unittest.TestCase):
    def probe(self, *responses):
        with patch("stream_pick.recorder._run_probe", side_effect=responses) as run:
            state = _has_decoded_frame("ffmpeg", Path("local.flv"))
        return state, run.call_args_list

    def test_lite_fallback_needs_nonempty_output(self):
        state, calls = self.probe(result(1), result(0))
        self.assertIs(state, True)
        self.assertEqual(len(calls), 2)
        self.assertIn("framecrc", calls[0].args[0])
        self.assertEqual(calls[1].args[0][-5:], ["-abort_on", "empty_output", "-f", "null", "-"])
        self.assertLessEqual(calls[1].kwargs["timeout"], calls[0].kwargs["timeout"])
        for call in calls:
            cmd = call.args[0]
            self.assertEqual(cmd[cmd.index("-protocol_whitelist") + 1], "file")
            self.assertTrue(call.kwargs["discard_errors"])

    def test_lite_decode_failure_is_not_accepted(self):
        for code in (69, -1094995529, 3199971767):
            with self.subTest(code=code):
                self.assertIs(self.probe(result(1), result(code))[0], False)
                state, calls = self.probe(result(code))
                self.assertIs(state, False)
                self.assertEqual(len(calls), 1)

    def test_missing_tools_or_timeout_are_retryable_unknowns(self):
        for fault in (FileNotFoundError(), InterruptedError(), subprocess.TimeoutExpired("ffmpeg", 3)):
            state, calls = self.probe(fault)
            self.assertIsNone(state)
            self.assertEqual(len(calls), 1)
        state, calls = self.probe(result(1), result(1))
        self.assertIsNone(state)
        self.assertEqual(len(calls), 2)
        self.assertIs(self.probe(result(0, b"0, 0, 0, 1, 32, 0xab\n"))[0], True)

    def test_cancel_waiting_for_slot_does_not_spawn(self):
        stop = threading.Event()
        stop.set()
        with patch("stream_pick.recorder._FRAME_SLOTS", threading.BoundedSemaphore(0)), \
                patch("stream_pick.recorder._run_probe") as run:
            self.assertIsNone(_has_decoded_frame("ffmpeg", Path("a.flv"), stop))
        run.assert_not_called()

    def test_unknown_after_live_progress_does_not_switch_cdn_or_count_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            info = fake_room()
            manager = Mock()
            manager.get_settings.return_value = GlobalSettings(reconnect_delay=3, min_free_mb=0)
            manager.get_room.return_value = RoomConfig(room_id="1")
            manager.record_root.return_value = Path(tmp)
            manager.client.return_value.fetch_room.return_value = info
            session = RecorderSession(manager, "1", info)
            routes, delays, paths = [], [], []

            def record(candidate, path, *_):
                paths.append(path)
                routes.append(candidate.line.cdn)
                path.write_bytes(b"retained")
                reason = ("duration_limit", "end", "stop")[len(paths)-1]
                return SegmentOutcome(outcome=reason, runtime=35, size=8, started=True,
                                      unverified=True, probe_unknown=True)

            session._record_media = record
            session._wait_or_stop = lambda delay: delays.append(delay) or len(delays) > 2
            with self.assertLogs("stream_pick", "DEBUG") as logs:
                session._capture()
            self.assertEqual(routes, ["A", "A", "A"])
            self.assertEqual(delays, [3])
            self.assertTrue(all(p.read_bytes() == b"retained" for p in paths))
            self.assertEqual(manager.library.mark_pending.call_count, 3)
            manager.record_segment.assert_not_called()
            self.assertFalse(any("已保存" in line for line in logs.output))
            self.assertTrue(any("重新扫描" in line for line in logs.output))
