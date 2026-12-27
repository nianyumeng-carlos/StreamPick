import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace as NS
from unittest.mock import Mock, patch

from stream_pick import clips, cli
from stream_pick.config import AppConfig, GlobalSettings, RoomConfig, load_config, save_config
from stream_pick.dance import (DanceGate, DanceReading, PreRoll, build_detection_command,
                               dual_output_command)
from stream_pick.ffmpeg_utils import find_ffmpeg
from stream_pick.huya import StreamCandidate
from stream_pick.library import Library
from stream_pick.manager import RecorderManager
from stream_pick.media import HIDDEN, check_space, clock_text, parse_clock, probe
from stream_pick.models import RoomInfo
from stream_pick.naming import reserve_path
from stream_pick.recorder import RecorderSession, group_reconnect_segments
from tests.test_recorder import make_segment

FFMPEG = find_ffmpeg()
MEDIA = FFMPEG and (FFMPEG.with_name("ffprobe.exe").exists() or shutil.which("ffprobe"))


def synthetic(path, duration=6):
    subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-f", "lavfi", "-i",
                    f"testsrc2=s=320x180:r=25:d={duration}", "-f", "lavfi", "-i",
                    f"sine=frequency=500:duration={duration}", "-c:v", "libx264",
                    "-g", "25", "-c:a", "aac", str(path)], creationflags=HIDDEN, check=True)


class HighlightTests(unittest.TestCase):
    def test_tail_is_not_an_action(self):
        samples = [(t, 70 if t < 12 or 100 <= t < 110 else 0, 0) for t in range(290)]
        self.assertEqual(clips.highlights(samples, 290), [(0, 16), (97, 114)])

    def test_filter_brief_noise_and_join_short_gaps(self):
        samples = [(i, 80 if i in [0, 1, 2, 4, 5, 6, 23, 24] else 0, 0) for i in range(30)]
        self.assertEqual(clips.highlights(samples, 30, after=0), [(0, 7)])

    def test_loops_do_not_count(self):
        self.assertEqual(clips.highlights([(t, 99, 1) for t in range(50)], 50), [])

    def test_gaps_are_not_strong_evidence(self):
        self.assertEqual(clips.highlights([(1, 90, 0), (200, 90, 0)], 240), [])

    def test_padding_clipped_and_no_overlaps(self):
        self.assertEqual(clips.normalize_ranges([(4, 8), (0, 6), (9, 10)], 10), [(0, 8), (9, 10)])
        self.assertRaises(ValueError, clips.normalize_ranges, [(0, 11)], 10)
        self.assertRaises(ValueError, clips.normalize_ranges, [(1, 1)], 10)

    def test_time_parser(self):
        self.assertEqual(parse_clock("1:03.5"), 63.5)
        self.assertEqual(parse_clock(clock_text(3610.1)), 3610.1)
        for text in ("-1", "NaN", "1:65", "inf", "20:xx"):
            self.assertRaises(ValueError, parse_clock, text)

    def test_breaks_freeze_not_reset_tail(self):
        gate = DanceGate()
        for t in range(1, 10):
            gate.update(.99, t)
        for t in range(10, 192):
            if t == 120:
                gate.interrupt()
                continue
            gate.update(0, t)
        self.assertTrue(gate.dancing)
        gate.update(0, 192)
        self.assertFalse(gate.dancing)

    def test_preroll_keeps_only_recent_blocks(self):
        buffer = PreRoll()
        for t in range(100):
            buffer.push(bytes([t]), t, 2)
        self.assertEqual(b"".join(buffer.snapshot()), b"abc")

    def test_room_overrides(self):
        cfg = RoomConfig.from_dict({"room_id": "1", "dance_stop_seconds": 22, "pre_roll_seconds": 0})
        base = GlobalSettings(dance_sensitivity="high", pre_roll_seconds=15)
        local = cfg.detection_settings(base)
        self.assertEqual((local.dance_stop_seconds, local.pre_roll_seconds, local.dance_sensitivity),
                         (22, 0, "high"))
        self.assertEqual(base.dance_stop_seconds, 180)

    def test_cumulative_limits(self):
        parts = [make_segment(i, "end") for i in range(4)]
        for part in parts:
            part.duration = 2400
            part.size = 20 * 1048576
        self.assertEqual([len(g) for g in group_reconnect_segments(parts, 7200)], [3, 1])
        self.assertEqual([len(g) for g in group_reconnect_segments(parts, 0, 40 * 1048576)], [2, 2])


class LocalTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.config = self.root / "config.json"
        self.lib = Library(self.config)
        self.file = self.root / "中文 test's.flv"
        self.cancel = threading.Event()

    def test_exclusive_names_and_duplicate_merge(self):
        self.file.write_bytes(b"original")
        self.assertNotEqual(reserve_path(self.file), self.file)
        session = RecorderSession(Mock(), "1", RoomInfo("1", streamer="name"))
        group = [make_segment(i, "end", str(self.file)) for i in range(2)]
        with patch("subprocess.run") as run:
            session._merge_segment_group(group, Path("ffmpeg"))
            run.assert_not_called()
        self.assertEqual(self.file.read_bytes(), b"original")

    def test_disk_reserve(self):
        with patch("stream_pick.media.available", return_value=100):
            self.assertRaises(OSError, check_space, self.root, 1)
            check_space(self.root, 0)

    def test_save_failure_atomic(self):
        mgr = RecorderManager(self.config, monitor=False)
        old = mgr.get_settings()
        with patch("stream_pick.manager.save_config", side_effect=PermissionError):
            self.assertRaises(PermissionError, mgr.update_settings, replace(old, poll_interval=91))
            self.assertRaises(PermissionError, mgr.add_room, RoomInfo("123"))
        self.assertEqual(mgr.get_settings(), old)
        self.assertEqual(mgr.config.rooms, [])
        self.assertEqual(load_config(self.config).settings, old)

    def test_query_does_not_record_or_rewrite(self):
        save_config(self.config, AppConfig(rooms=[RoomConfig(room_id="123")]))
        info = RoomInfo("123", status="live", lines=[NS(cdn="X")])
        client = NS(fetch_room=lambda _: info)
        factory = Mock()
        watcher = Mock()
        mgr = RecorderManager(self.config, monitor=False, query=True, client_factory=lambda _: client,
                              session_factory=factory, watcher_factory=watcher)
        with patch("stream_pick.manager.save_config") as save:
            cli._wait_for_initial(mgr)
            self.assertTrue(mgr.snapshot()["rooms"][0]["is_live"])
            mgr.shutdown()
            save.assert_not_called()
        factory.assert_not_called()
        watcher.assert_not_called()

    def test_history_changes_and_rescan(self):
        self.file.write_bytes(b"source")
        self.lib.record(self.file, "123", "name", 12., [(1, 50, 0)], "normal")
        item = self.lib.item(self.file)
        self.lib.change(item, favorite=True, edits=[(1., 3.)], feedback="正确")
        self.lib.scan(self.root)
        self.assertEqual(self.lib.item(self.file)["edits"], [[1., 3.]])
        self.assertTrue(self.lib.rows()[0]["favorite"])
        self.file.write_bytes(b"replacement")
        self.assertRaises(ValueError, self.lib.change, item, favorite=False)
        self.assertIsNone(self.lib.item(self.file)["edits"])

    @unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
    def test_media_workflow(self):
        synthetic(self.file)
        original = self.file.read_bytes()
        self.assertTrue(clips.preview(FFMPEG, self.file, .5))
        def render(**kwargs):
            return clips.export(FFMPEG, self.file, [(1., 2.), (3., 5.)], self.cancel, Mock(),
                                reserve=0, **kwargs)
        first = render()
        self.assertEqual(len(first), 2)
        self.assertAlmostEqual(probe(FFMPEG, first[1])["duration"], 2, delta=.2)
        self.assertTrue(set(first).isdisjoint(render()))
        fast = render(precise=False)
        self.assertEqual(fast[0].suffix, ".mkv")
        collection = render(combine=True)
        self.assertEqual(len(collection), 1)
        meta = probe(FFMPEG, collection[0])
        self.assertTrue(meta["audio"] and meta["video"])
        self.assertAlmostEqual(meta["duration"], 3., delta=.3)
        self.cancel.set()
        self.assertRaises(InterruptedError, render)
        self.assertEqual(self.file.read_bytes(), original)

    @unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
    def test_offline_sampler(self):
        synthetic(self.file)
        detector = Mock()
        detector.reading.return_value = DanceReading(score=.8, pose_available=True)
        samples = clips.analyze(FFMPEG, self.file, probe(FFMPEG, self.file), self.cancel, Mock(),
                                detector_factory=lambda: detector)
        self.assertAlmostEqual(len(samples), 24, delta=1)
        self.assertEqual(len(clips.highlights(samples, 6)), 1)
        self.assertEqual(len(detector.ingest_audio.call_args.args[0]), 8000)

    @unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
    def test_two_pipes_one_input(self):
        synthetic(self.file, 2)
        cmd = dual_output_command(build_detection_command(FFMPEG, "unused", "video"))
        cmd = [str(FFMPEG), "-v", "quiet", "-i", str(self.file), *cmd[cmd.index("-map"):]]
        proc = subprocess.run(cmd, capture_output=True, check=True, timeout=8, creationflags=HIDDEN)
        self.assertGreaterEqual(len(proc.stdout), 7 * 224 * 126 * 3)
        self.assertGreater(len(proc.stderr), 60000)

    @unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
    def test_live_record_progress_and_error(self):
        manager = NS(ffmpeg_path=lambda: FFMPEG, emit=Mock(), room_name=lambda _: "A")
        info = RoomInfo("1", streamer="A", title="demo")
        session = RecorderSession(manager, "1", info)
        session.on_dance(dict(connected=True, score=.9))
        cmd = [str(FFMPEG), "-v", "warning", "-progress", "pipe:2", "-f", "lavfi",
               "-i", "testsrc2=s=160x120:d=1", "-c:v", "flv", "-y", str(self.file)]
        with patch("stream_pick.recorder.build_ffmpeg_command", return_value=cmd):
            result = session._record_media(StreamCandidate(NS(cdn="x", headers={}), "file", ""),
                                           self.file, info, None, datetime.now(), 1, "demo", GlobalSettings())
        self.assertTrue(result.started)
        self.assertGreater(len(session._samples), 0)
        self.assertEqual(session._samples[-1][1], 90)
        manager.emit.reset_mock()
        bad = self.root / "empty.flv"
        result = session._record_media(StreamCandidate(NS(cdn="x", headers={}), "file", "missing-file"),
                                       bad, info, None, datetime.now(), 2, "demo", GlobalSettings())
        self.assertFalse(result.started)
        manager.emit.assert_not_called()

    @unittest.skipUnless(MEDIA, "FFmpeg + ffprobe required")
    def test_merge_real_video_and_timeline(self):
        synthetic(self.file, 2)
        second = self.root / "two.flv"
        shutil.copyfile(self.file, second)
        manager = NS(get_settings=GlobalSettings, record_merge=Mock(), library=self.lib)
        session = RecorderSession(manager, "1", RoomInfo("1", streamer="A"))
        group = [make_segment(n, "end", str(path)) for n, path in enumerate((self.file, second))]
        for seg in group:
            seg.size = self.file.stat().st_size
            seg.samples = [(.5, 80, 0)]
            seg.pins = [(.7, "高光")]
        for part in group:
            part.file_stamp = Path(part.path).stat()
        session._merge_segment_group(group, FFMPEG)
        self.assertFalse(second.exists())
        self.assertAlmostEqual(self.lib.item(self.file)["samples"][1][0], 2.5, delta=.15)
        pins = self.lib.item(self.file)["pins"]
        self.assertEqual(pins[0], [.7, "高光"])
        self.assertAlmostEqual(pins[1][0], 2.7, delta=.15)
        self.assertAlmostEqual(probe(FFMPEG, self.file)["duration"], 4, delta=.2)
