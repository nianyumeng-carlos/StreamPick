"""Offline FFmpeg ownership tests. No external processes or media required."""
from datetime import datetime
import io
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, call, patch

from stream_pick.config import GlobalSettings
from stream_pick.recorder import RecorderSession


class OwnershipTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "partial.flv"
        self.path.touch()
        self.info = SimpleNamespace(title="test", streamer="QA")
        self.route = SimpleNamespace(url="synthetic", line=SimpleNamespace(headers={}, cdn="test"),
                                     scheme="file")
        self.session = RecorderSession(Mock(ffmpeg_path=lambda: Path("ffmpeg")), "1", self.info)
        self.proc = Mock(stderr=io.BytesIO())
        self.proc.poll.return_value = None
        self.start = patch("stream_pick.recorder.subprocess.Popen", return_value=self.proc)
        self.spawn = self.start.start()
        self.addCleanup(self.start.stop)

    def record(self):
        return self.session._record_media(self.route, self.path, self.info, None, datetime.now(),
                                          1, "test", GlobalSettings(min_free_mb=0))

    def test_after_reader_start(self):
        with patch.object(self.session, "_mark_current", side_effect=RuntimeError("init")):
            with self.assertRaisesRegex(RuntimeError, "init"):
                self.record()
        self.proc.wait.assert_called_once_with(timeout=6.0)
        self.proc.stdin.close.assert_called_once()
        self.assertTrue(self.proc.stderr.closed)

    def test_cancel_racing_chat_failure(self):
        def fail(enabled):
            self.session.request_stop("manual")
            raise MemoryError("chat allocation")
        self.session._chat = Mock()
        self.session._chat.enable.side_effect = fail
        self.session._media_seconds = 1.0
        self.path.write_bytes(b"partial")
        with self.assertRaisesRegex(MemoryError, "chat allocation"):
            self.record()
        self.assertTrue(self.session._stop_event.is_set())
        self.proc.stdin.write.assert_called_once_with(b"q\n")
        self.proc.wait.assert_called_once_with(timeout=6.0)
        self.proc.stdin.close.assert_called_once()
        self.assertTrue(self.proc.stderr.closed)
        self.assertEqual(self.path.read_bytes(), b"partial")

    def test_broken_pipe_escalates_and_reaps(self):
        self.proc.stdin.write.side_effect = BrokenPipeError()
        self.proc.terminate.side_effect = OSError()
        self.proc.wait.side_effect = [subprocess.TimeoutExpired("test", t) for t in (6, 3)] + [-1]
        self.session._stop_process(self.proc)
        self.proc.terminate.assert_called_once()
        self.proc.kill.assert_called_once()
        self.assertEqual(self.proc.wait.call_args_list, [call(timeout=t) for t in (6, 3, 2)])
        self.proc.stdin.close.assert_called_once()
        self.assertTrue(self.proc.stderr.closed)

    def test_transient_wait_error(self):
        self.proc.wait.side_effect = [OSError("transient"), -1]
        self.session._stop_process(self.proc)
        self.proc.terminate.assert_called_once()
        self.assertEqual(self.proc.wait.call_count, 2)
        self.proc.stdin.close.assert_called_once()
        self.assertTrue(self.proc.stderr.closed)

    def test_unconfirmed_exit_never_probes_or_publishes(self):
        self.path.write_bytes(b"still writing")
        self.session.request_stop("manual")
        self.proc.wait.side_effect = subprocess.TimeoutExpired("PRIVATE_COMMAND", 2)
        self.proc.kill.side_effect = PermissionError()
        with patch("stream_pick.recorder._has_decoded_frame", return_value=True) as probe:
            import traceback
            with self.assertRaisesRegex(RuntimeError, "FFmpeg") as ctx:
                self.record()
            self.assertNotIn("PRIVATE_COMMAND", "".join(traceback.format_exception(ctx.exception)))
            probe.assert_not_called()
        self.assertEqual(self.proc.wait.call_count, 3)
        self.proc.stdin.close.assert_called_once()
        self.assertTrue(self.proc.stderr.closed)
        self.session.manager.emit.assert_not_called()
        self.assertEqual(self.path.read_bytes(), b"still writing")

    def test_preserve_content_on_spawn_error(self):
        def fail(*args, **kwargs):
            self.path.write_bytes(b"changed after reservation")
            raise OSError("spawn failed")
        self.spawn.side_effect = fail
        self.assertEqual(self.record().outcome, "start_failed")
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.read_bytes(), b"changed after reservation")

    def test_missing_executable_preserves_content(self):
        self.path.write_bytes(b"changed after reservation")
        self.session.manager.ffmpeg_path = lambda: None
        self.assertEqual(self.record().outcome, "fatal")
        self.assertTrue(self.path.exists())
        self.assertEqual(self.path.read_bytes(), b"changed after reservation")

    def test_empty_reservation_on_spawn_error(self):
        self.spawn.side_effect = OSError("spawn failed")
        self.assertEqual(self.record().outcome, "start_failed")
        self.assertFalse(self.path.exists())
