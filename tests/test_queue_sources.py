"""Synthetic queue identity and restart regressions, never open user media."""
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace as NS
import hashlib
import json
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import unittest
from unittest.mock import patch

from stream_pick import compilation as mix
from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library
from stream_pick.media import HIDDEN

FF = shutil.which("ffmpeg")


def digest(p):
    return hashlib.sha256(p.read_bytes()).digest()


@unittest.skipUnless(FF and shutil.which("ffprobe"), "requires local FFmpeg tools")
class QueueSourceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            cls.data = []
            for color in ("red", "blue", "lime"):
                f = Path(tmp)/(color+".mp4")
                subprocess.run([FF, "-nostdin", "-v", "error", "-f", "lavfi", "-i",
                                "color=c="+color+":s=160x90:r=10:d=2", "-an", "-c:v", "libx264",
                                "-threads", "1", "-g", "10", str(f)], check=True, creationflags=HIDDEN)
                raw = f.read_bytes()
                n = 8192-len(raw)
                assert n >= 8
                cls.data.append(raw + struct.pack(">I4s", n, b"free") + bytes(n-8))
            assert len(set(cls.data)) == 3

    def setUp(self):
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.root = Path(td.name).resolve()
        if self._testMethodName.startswith("test_large_"):
            # Valid free box. Exercise the metadata-only branch without a large recording.
            n = 262144 - len(self.data[0])
            self.data = [v + struct.pack(">I4s", n, b"free") + bytes(n-8) for v in self.data]
        self.cfg = self.root/"qa.json"
        self.cfg.write_bytes(b"{}")
        self.lib = Library(self.cfg)
        self.files = [self.root/"红 A.mp4", self.root/"蓝 B.mp4"]
        for i, p in enumerate(self.files):
            p.write_bytes(self.data[i])
            self.lib.record(p, "42", "QA", 2., [], "normal", started=1767300000+i*3)
            self.lib.change(self.lib.item(p), favorite=1, edits=[[.2, 1.2]])
        self.manager = NS(library=self.lib, active_paths=set, ffmpeg_path=lambda: Path(FF),
                          get_settings=lambda: NS(min_free_mb=0))
        self.out = self.root/"拾流切片"
        self.out.mkdir()
        self.q = ExportQueue(self.manager)
        self.tracked = {p:digest(p) for p in self.files+[self.cfg]}
        self.rows = sorted(self.lib.rows(), key=lambda r:r["started"])
        self.stamp = self.files[0].stat().st_mtime_ns
        self.snapshot = self.index()

    def index(self):
        with self.lib.connect() as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
            return [tuple(r) for r in db.execute("select * from recordings order by path")]

    def tearDown(self):
        self.assertEqual(self.snapshot, self.index())
        for path, sha in self.tracked.items():
            self.assertEqual(digest(path), sha)
        self.assertFalse(any(f.is_dir() for f in self.out.iterdir()))

    def plan(self, marked=False):
        if marked:
            sources = mix.prepare(Path(FF), self.rows, self.lib, set, threading.Event(), lambda *a: None)
            return Plan.custom(sources, self.out, "精确", True)
        album = NS(title="QA", day="2026-01-02")
        return Plan.daily(album, [NS(row=r) for r in self.rows])

    def seed(self, marked=False):
        plan = self.plan(marked)
        self.prior = self.out/(plan.name+".mp4")
        self.prior.write_bytes(b"untouched")
        self.tracked[self.prior] = digest(self.prior)
        self.assertEqual(self.q.enqueue([plan]), 1)

    def execute(self, restart=True):
        if restart:
            self.manager.library = Library(self.cfg)
            self.q = ExportQueue(self.manager)
            self.assertTrue(self.q.paused)
            self.q.paused = False
        self.q.tick()
        self.assertIsNotNone(self.q.thread)
        self.q.thread.join(15)
        self.assertFalse(self.q.thread.is_alive())
        self.q.tick()
        self.assertIsNone(self.q.current)
        job, = ExportQueue(self.manager).jobs
        self.assertEqual(job.state, self.q.jobs[0].state)
        return job

    def colors(self, job):
        raw = subprocess.check_output([FF, "-v", "error", "-threads", "1", "-i", job.detail,
            "-filter_threads", "1", "-vf", "scale=1:1", "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"],
            creationflags=HIDDEN)
        return "".join("RGB"[max(range(3), key=lambda c:raw[i+c])] for i in range(0,len(raw),3))

    def reject(self, job):
        if job.state=="done":
            self.fail("wrong output persisted as done: "+self.colors(job))
        self.assertEqual(job.state, "failed")
        self.assertEqual(list(self.out.iterdir()), [self.prior])

    def replace(self, inplace=False):
        a = self.files[0]
        if inplace:
            a.write_bytes(self.data[2])
        else:
            saved = self.root/"saved.mp4"
            assert a.parent == saved.parent == self.root and not saved.exists()
            a.rename(saved)
            self.tracked[saved] = self.tracked.pop(a)
            a.write_bytes(self.data[2])
        os.utime(a, ns=(self.stamp, self.stamp))
        self.assertEqual((a.stat().st_size, a.stat().st_mtime_ns), (len(self.data[0]), self.stamp))
        self.tracked[a] = digest(a)

    def test_daily_restart_replacement(self):
        self.seed()
        self.replace()
        self.reject(self.execute())

    def test_marked_restart_in_place_preserves_size_and_mtime(self):
        self.seed(True)
        self.replace(inplace=True)
        self.reject(self.execute())

    def test_late_replacement_before_publish(self):
        self.seed()
        join = mix._join

        def changed(*args, **kw):
            result = join(*args, **kw)
            self.replace()
            return result

        with patch.object(mix, "_join", side_effect=changed):
            self.reject(self.execute(False))

    def test_unchanged_retry_and_collision(self):
        self.seed(True)
        self.manager.active_paths = lambda: {self.files[0]}
        self.reject(self.execute())
        self.manager.active_paths = set
        self.q.retry(self.q.jobs[0])
        job = self.execute()
        self.assertEqual(job.state, "done", job.detail)
        self.assertNotEqual(Path(job.detail), self.prior)
        colors = self.colors(job)
        self.assertTrue(colors.startswith("RRRRR") and colors.endswith("BBBBB") and "G" not in colors)

    def test_moved_then_restored(self):
        self.seed()
        a = self.files[0]
        saved = self.root/"moved.mp4"
        assert a.parent == saved.parent == self.root and not saved.exists()
        a.rename(saved)
        try:
            self.reject(self.execute())
        finally:
            saved.rename(a)
        self.q.retry(self.q.jobs[0])
        job = self.execute()
        self.assertEqual(job.state, "done", job.detail)
        self.assertEqual(self.colors(job), "R"*20 + "B"*20)

    def test_removed(self):
        self.seed()
        # Simulate a removed leaf by detaching it from its indexed path.
        a = self.files[0]
        orphan = self.root/"unindexed.dat"
        assert a.parent == orphan.parent == self.root and not orphan.exists()
        a.rename(orphan)
        self.tracked[orphan] = self.tracked.pop(a)
        self.reject(self.execute(False))

    def test_growing(self):
        self.seed()
        a = self.files[0]
        with a.open("ab") as writer:
            writer.write(b"more")
            writer.flush()
            self.tracked[a] = digest(a)
            self.reject(self.execute())

    @unittest.skipUnless(os.name=="nt","Windows writer detection")
    def test_external_writer_open_before_growth(self):
        self.seed()
        with self.files[0].open("ab"):
            self.reject(self.execute())
        self.q.retry(self.q.jobs[0])
        result = self.execute()
        self.assertEqual(result.state, "done", result.detail)

    def test_legacy_plan_kept_and_requires_selection(self):
        plan = self.plan()
        self.prior = self.out/"existing.mp4"
        self.prior.write_bytes(b"untouched")
        self.tracked[self.prior] = digest(self.prior)
        raw = asdict(plan)
        for r in raw["rows"]:
            for key in set(r)-{"path","stamp","size","started","room","name"}:
                del r[key]
        encoded = json.dumps(raw,ensure_ascii=False)
        with self.lib.connect() as db:
            db.execute("INSERT INTO exports(plan,state,detail) VALUES(?,'waiting','')", (encoded,))
        job = self.execute()
        self.reject(job)
        self.assertIn("重新选择", job.detail)
        self.assertEqual(job.stored_plan, encoded)

    def test_large_same_path_different_id(self):
        self.seed()
        self.replace()
        self.reject(self.execute())

    def test_large_in_place_same_size_and_time(self):
        self.seed(True)
        self.replace(inplace=True)
        self.reject(self.execute())

    def test_large_healthy_retry_after_active(self):
        self.seed()
        self.manager.active_paths = lambda: {self.files[1]}
        self.reject(self.execute())
        self.manager.active_paths = set
        self.q.retry(self.q.jobs[0])
        job = self.execute()
        self.assertEqual(job.state, "done", job.detail)
        self.assertEqual(self.colors(job), "R"*20+"B"*20)

    def test_stale_prepared_edit_not_queued(self):
        prepared = self.plan(True)
        self.replace()
        with self.assertRaisesRegex(ValueError, "重新选择"):
            self.q.enqueue([prepared])
        self.assertFalse(ExportQueue(self.manager).jobs)
