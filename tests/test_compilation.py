import hashlib
import json
import shutil
from types import SimpleNamespace
import os
import subprocess
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import Mock, patch

from stream_pick import compilation as mix
from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library
from stream_pick.media import HIDDEN, probe
from tests.test_studio import FFMPEG, MEDIA


def row(path, room="", date="2026-01-01"):
    return dict(room=room, path=str(path), stamp=int(datetime.fromisoformat(date).timestamp()*1e9))


class DayTests(unittest.TestCase):
    def test_group_by_room_and_start_across_scans(self):
        a = row("101-测试/录制-101-20261221-235950-001-晚场.flv", date="2026-12-22")
        b = row("录制-101-20261221-195950-001-早场.flv", "101")
        c = row("录制-101-20261222-000010-001-晚场.flv", "101")
        d = row("录制-102-20261221-201011-001-晚场.flv", "102")
        e = row("录制-101-20261221-235950-001-晚场-预录.ts", "101")
        self.assertEqual(mix.same_day(a, [a, c, b, d, e]), [b, a])
        self.assertEqual(mix.recording_info(a)[1], "测试")

    def test_missing_room_and_distinct_platforms(self):
        a = row("a.mp4")
        self.assertEqual(mix.same_day(a, [a, row("b.mp4")]), [a])
        b = row("录制-抖音：123-20261021-100000-001-直播.mp4")
        c = row("c.mp4", "抖音:123", "2026-10-21")
        self.assertEqual(mix.same_day(b, [b, c, row("d.mp4", "123", "2026-10-21")]), [c, b])


@unittest.skipUnless(MEDIA, "需要 ffmpeg 和 ffprobe")
class CompilationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "拾流切片"
        self.library = Library(self.root / "config.json")
        self.cancel = threading.Event()
        self.report = Mock()
        self.a = self.make("第一段 '蓝色'.mp4", "blue")
        self.b = self.make("第二段 录像.mp4", "red")

    def make(self, name, color, size="320x180", mute=False):
        path = self.root / name
        cmd = [str(FFMPEG), "-v", "error", "-nostdin", "-f", "lavfi",
               "-i", f"color=c={color}:s={size}:r=25:d=2"]
        if not mute:
            cmd += ["-f", "lavfi", "-i", "sine=frequency=440:duration=2", "-c:a", "aac"]
        subprocess.run(cmd + ["-c:v", "libx264", "-g", "25", str(path)], check=True,
                       creationflags=HIDDEN)
        self.library.record(path, "555", "测试", 2, [], "normal")
        return path

    def sources(self, *paths):
        rows = [r for r in self.library.rows() if Path(r["path"]) in paths]
        return mix.prepare(FFMPEG, rows, self.library, set, self.cancel, self.report)

    def export(self, sources, **kw):
        return mix.export(FFMPEG, sources, self.out, "合集.mp4", self.cancel, self.report,
                          active_paths=kw.pop("active_paths", set), reserve=0, **kw)

    def pixel(self, path, t):
        return tuple(subprocess.check_output([str(FFMPEG), "-v", "error", "-ss", str(t),
                     "-i", str(path), "-frames:v", "1", "-vf", "scale=1:1", "-f", "rawvideo",
                     "-pix_fmt", "rgb24", "pipe:1"], creationflags=HIDDEN))

    def test_queue_snapshot_order_chapters_and_decode(self):
        sources = self.sources(self.a, self.b)
        sources.sort(key=lambda s: s.path == self.a)  # red, then blue
        for s in sources:
            s.marks = [(.3, 1.4)]
        manager = SimpleNamespace(library=self.library, active_paths=set, ffmpeg_path=lambda: FFMPEG,
                                  get_settings=lambda: SimpleNamespace(min_free_mb=0))
        q = ExportQueue(manager)
        q.enqueue([Plan.custom(sources, self.out, "精确", True),
                   Plan.custom(sources, self.out, "完整", False)])
        sources[0].marks.clear()
        q = ExportQueue(manager)
        self.assertTrue(q.paused)
        q.paused = False
        for _ in range(2):
            q.tick()
            q.thread.join(30)
        q.tick()
        for job, expected in zip(q.jobs, (1.1, 2.0)):
            self.assertEqual(job.state, "done", job.detail)
            target = Path(job.detail)
            self.assertGreater(self.pixel(target, .5)[0], 180)
            self.assertGreater(self.pixel(target, expected+.5)[2], 180)
            tool = FFMPEG.with_name("ffprobe.exe")
            data = json.loads(subprocess.check_output([str(tool if tool.is_file() else shutil.which("ffprobe")),
                              "-v", "error", "-show_chapters", "-of", "json", str(target)],
                              creationflags=HIDDEN))
            chapters = data["chapters"]
            self.assertEqual(len(chapters), 2)
            self.assertAlmostEqual(float(chapters[1]["start_time"]), expected, delta=.1)
            self.assertIn("02", chapters[1]["tags"]["title"])
            subprocess.run([str(FFMPEG), "-v", "error", "-xerror", "-i", str(target), "-f", "null", "-"],
                           check=True, creationflags=HIDDEN)

    def test_fast_concat_reverse_order_collision_and_originals(self):
        sources = self.sources(self.a, self.b)
        original = [hashlib.sha256(p.read_bytes()).hexdigest() for p in [self.a, self.b]]
        self.assertTrue(mix.can_copy(sources))
        self.out.mkdir()
        existing = self.out / "合集.mp4"
        existing.write_bytes(b"existing")
        with patch.object(mix, "_normalize", side_effect=AssertionError("unexpected transcode")):
            result = self.export(sources[::-1])
        self.assertEqual(existing.read_bytes(), b"existing")
        self.assertEqual(result.name, "合集_2.mp4")
        self.assertGreater(self.pixel(result, .6)[0], 200)
        self.assertGreater(self.pixel(result, 2.6)[2], 200)
        self.assertAlmostEqual(probe(FFMPEG, result)["duration"], 4, delta=.12)
        self.assertEqual(original, [hashlib.sha256(p.read_bytes()).hexdigest() for p in [self.a, self.b]])
        self.library.scan(self.root)
        self.assertEqual(len(self.library.rows()), 2)

    def test_mixed_dimensions_and_silence(self):
        c = self.make("静音竖屏.mp4", "red", "180x320", mute=True)
        sources = self.sources(self.a, c)
        self.assertFalse(mix.can_copy(sources))
        result = self.export(sources)
        info = probe(FFMPEG, result)
        self.assertAlmostEqual(info["duration"], 4, delta=.15)
        self.assertTrue(info["audio"])
        self.assertEqual(info["streams"][0]["width"], 320)
        self.assertGreater(self.pixel(result, 2.5)[0], 100)

    def test_manual_marks_and_missing_marks(self):
        self.library.change(self.library.item(self.a), edits=[(.2, .8), (1, 1.4)])
        with self.assertRaisesRegex(ValueError, "没有舞段"):
            self.export(self.sources(self.a, self.b), marked=True)
        self.library.change(self.library.item(self.b), edits=[(.3, 1.6)])
        result = self.export(self.sources(self.a, self.b), marked=True)
        self.assertAlmostEqual(probe(FFMPEG, result)["duration"], 2.3, delta=.15)
        self.assertEqual(self.library.item(self.b)["edits"], [[.3, 1.6]])

    def test_active_changed_duplicates_and_cancel(self):
        s = self.sources(self.a, self.b)
        with self.assertRaisesRegex(ValueError, "不同"):
            self.export([s[0], s[0]])
        with self.assertRaisesRegex(ValueError, "录制"):
            self.export(s, active_paths=lambda: {self.b})
        self.cancel.set()
        with self.assertRaises(InterruptedError):
            self.export(s)
        self.cancel.clear()
        os.utime(self.b, (1, 1))
        with self.assertRaisesRegex(ValueError, "变化"):
            self.export(s)
        self.assertFalse(self.out.exists())

    def test_flv_to_mp4_preserves_audio_video_and_duration(self):
        files = []
        for p in (self.a, self.b):
            flv = p.with_suffix(".flv")
            subprocess.run([str(FFMPEG), "-v", "error", "-nostdin", "-i", str(p),
                            "-c", "copy", str(flv)], check=True, creationflags=HIDDEN)
            files.append({"path": str(flv)})
        sources = mix.prepare(FFMPEG, files, self.library, set, self.cancel, self.report)
        result = self.export(sources)
        info = probe(FFMPEG, result)
        self.assertTrue(info["video"] and info["audio"])
        self.assertAlmostEqual(info["duration"], 4, delta=.2)
        self.assertEqual(len(self.library.rows()), 2)

    def test_failed_copy_retries_and_cancel_does_not_publish(self):
        sources = self.sources(self.a, self.b)
        with patch.object(mix, "_join", side_effect=[ValueError("timestamps"), InterruptedError()]):
            with self.assertRaises(InterruptedError):
                self.export(sources)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_cancel_after_spawn_and_disk_failure_preserve_inputs(self):
        sources = self.sources(self.a, self.b)

        def hashes():
            return [hashlib.sha256(p.read_bytes()).digest() for p in (self.a, self.b)]

        original = hashes()
        spawn = subprocess.Popen
        children = []

        def stop_on_export(cmd, **kwargs):
            proc = spawn(cmd, **kwargs)
            if "-progress" in cmd:
                children.append(proc)
                self.cancel.set()
            return proc

        with patch.object(subprocess, "Popen", side_effect=stop_on_export):
            with self.assertRaises(InterruptedError):
                self.export(sources)
        self.assertTrue(children)
        self.assertTrue(all(p.poll() is not None for p in children))
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(hashes(), original)

        self.cancel.clear()
        with patch.object(mix.clips, "check_space", side_effect=[None, OSError("disk full")]):
            with self.assertRaisesRegex(OSError, "disk full"):
                self.export(sources)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertEqual(hashes(), original)

    def test_revalidate_before_publish(self):
        s = self.sources(self.a, self.b)
        with self.assertRaisesRegex(ValueError, "录制"):
            self.export(s, active_paths=Mock(side_effect=[set(), {self.b}]))
        self.assertEqual(list(self.out.iterdir()), [])
