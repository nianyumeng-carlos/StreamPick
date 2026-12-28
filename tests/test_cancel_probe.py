"""Offline exercise of the real export queue with a slow ffprobe stand-in."""
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library


def cancel_during_probe(stop_only=False):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        paths = [root/'one.mp4', root/'two.mp4']
        for p in paths:
            p.write_bytes(b'qa-synthetic')
        manager = SimpleNamespace(
            library=Library(root/'config.json'), active_paths=set,
            ffmpeg_path=lambda: root/'ffmpeg.exe')
        q = ExportQueue(manager)
        q.enqueue([Plan([dict(path=str(p)) for p in paths], str(root/'out'), 'demo')])
        started = threading.Event()
        original = subprocess.Popen
        processes = []

        def spawn(cmd, **kwargs):
            proc = original([sys.executable, '-I', '-B', '-c', 'import time; time.sleep(2)'], **kwargs)
            processes.append(proc)
            started.set()
            return proc

        with patch('stream_pick.media.shutil.which', return_value='ffprobe'), \
                patch('stream_pick.media.subprocess.Popen', side_effect=spawn):
            q.tick()
            if not started.wait(4):
                q.shutdown()
                raise AssertionError('probe not reached')
            time.sleep(.06)
            start = time.perf_counter()
            if stop_only:
                q.stop(q.current)
                q.thread.join(5)
                q.tick()
            else:
                q.shutdown()
            elapsed = time.perf_counter() - start
        assert len(processes) == 1 and processes[0].poll() is not None
        assert all(p.read_bytes() == b'qa-synthetic' for p in paths)
        assert not (root/'out').exists()
        return elapsed, ExportQueue(manager).jobs[0].state


class CancelProbeTest(unittest.TestCase):
    def test_stop_and_shutdown(self):
        for stop_only in (False, True):
            with self.subTest(stop_only=stop_only):
                seconds, state = cancel_during_probe(stop_only)
                self.assertEqual(state, 'cancelled')
                self.assertLess(seconds, 1.5)

    def test_pre_cancel_never_spawns(self):
        from stream_pick.media import _run_probe
        stop = threading.Event()
        stop.set()
        with patch("stream_pick.media.subprocess.Popen") as spawn:
            with self.assertRaises(InterruptedError):
                _run_probe(["unused"], stop)
            spawn.assert_not_called()

    def test_timeout_and_long_output(self):
        from stream_pick.media import _run_probe
        cmd = [sys.executable, "-I", "-B", "-c"]
        with self.assertRaises(subprocess.TimeoutExpired):
            _run_probe(cmd + ["import time; time.sleep(3)"], threading.Event(), timeout=.25)
        result = _run_probe(cmd + ["import sys,time; time.sleep(.25); "
                                   "sys.stdout.write('x'*150000); sys.stderr.write('y'*120000)"],
                            threading.Event(), timeout=5)
        self.assertEqual(result.stdout, b'x'*150000)
        self.assertEqual(result.stderr, b'y'*120000)
