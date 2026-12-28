"""Offline media volume simulations, using only synthetic files under TemporaryDirectory."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor

from stream_pick.gui.review import ReviewPage
from stream_pick.gui.studio import Studio
from stream_pick.gui.theme import setup_theme
from stream_pick.jobs import ExportQueue, Plan
from stream_pick.library import Library


class OfflineScan(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "临时盘"
        self.sub = self.root / "part"
        self.sub.mkdir(parents=True)
        self.config = self.base / "qa.json"
        self.config.write_bytes(b"{}")
        self.lib = Library(self.config)
        self.paths = [self.root / "a.mp4", self.sub / "b.mp4", self.root / "c.mp4"]
        for i, p in enumerate(self.paths):
            p.write_bytes(b"mock" + bytes([i]))
            self.lib.record(p, "42", "QA", 5, [[0, .4]], "normal", pins=[1], started=1767300000+i)
            self.lib.change(self.lib.item(p), favorite=1, edits=[[1, 3]], feedback="正确")
        self.pending = self.sub / "pending.flv"
        self.pending.write_bytes(b"pending")
        self.lib.mark_pending(self.pending, "frames")
        self.extra = self.paths[1].with_suffix(".json")
        self.extra.write_bytes(b"{}")
        self.manager = SimpleNamespace(library=self.lib, active_paths=set,
                                       ffmpeg_path=lambda: None, record_root=lambda: self.root)
        self.jobs = ExportQueue(self.manager)
        self.jobs.enqueue([Plan(self.lib.rows(), str(self.base), "keep")])
        self.before = self.snapshot()
        self.hashes = self.fingerprint()

    def fingerprint(self):
        return [hashlib.sha256(p.read_bytes()).hexdigest()
                for p in self.paths + [self.pending, self.extra, self.config]]

    def snapshot(self):
        with self.lib.connect() as db:
            self.assertEqual(db.execute("pragma integrity_check").fetchone()[0], "ok")
            return [[tuple(row) for row in db.execute("select * from "+t+" order by rowid")]
                    for t in ("recordings", "pending_media", "exports")]

    def ui(self, page=ReviewPage):
        self.tk = tk.Tk()
        self.tk.withdraw()
        self.addCleanup(self.tk.destroy)
        setup_theme(self.tk)
        self.page = page(self.tk, SimpleNamespace(manager=self.manager, rail_width=210,
                                                enqueue=self.jobs.enqueue))
        self.page.pack()
        self.refresh(False)

    def refresh(self, scan=True):
        self.page.refresh(scan)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            self.tk.update()
            if not (getattr(self.page, "loading", False) or getattr(self.page, "busy", False)
                    or getattr(self.page, "decoding", False)):
                return
            time.sleep(.01)
        self.fail("refresh timeout")

    def cycle(self, folder, scan=True):
        assert folder in (self.root, self.sub) and self.base in folder.resolve().parents
        away = self.base / "offline"
        assert not away.exists()
        folder.rename(away)
        try:
            self.refresh(scan)
            self.assertEqual(self.before, self.snapshot())
            tip = str(self.page.tip["text"])
        finally:
            away.rename(folder)
        self.refresh()
        self.assertEqual(self.hashes, self.fingerprint())
        self.assertEqual(self.before, self.snapshot())
        return tip

    def selection(self, folder, scan):
        self.ui()
        self.assertEqual(len(self.page.checked), 3)
        self.page._toggle(1)
        self.assertEqual(self.page.checked, {0, 2})
        tip = self.cycle(folder, scan)
        self.page.go.invoke()
        jobs = self.snapshot()[2]
        self.assertEqual(len(jobs), 2)
        plan = json.loads(jobs[-1][1])
        ids = [self.paths.index(Path(r["path"])) for r in plan["rows"]]
        self.assertEqual(ids, [0, 2], (tip, ids))
        self.assertIn("重试", tip)
        self.assertNotIn("重试", str(self.page.tip["text"]).replace("待复核可单独重试", ""))

    def test_whole_volume_scan(self):
        self.selection(self.root, True)

    def test_partial_volume_auto_refresh(self):
        self.selection(self.sub, False)

    def test_listing_denied(self):
        self.ui()
        scandir = os.scandir

        def denied(path):
            if path == str(self.sub) or path == self.sub:
                raise PermissionError("private-diagnostic")
            return scandir(path)

        with patch("os.scandir", denied):
            self.refresh()
            self.assertEqual(self.snapshot(), self.before)
            self.assertNotIn("private-diagnostic", self.page.tip["text"])
            self.assertIn("扫描未完成", self.page.tip["text"])
        self.refresh()
        self.assertEqual(self.snapshot(), self.before)

    def test_studio_root_denied(self):
        self.ui(Studio)
        with patch("os.scandir", side_effect=PermissionError("private-diagnostic")):
            self.refresh()
            self.assertEqual(self.before, self.snapshot())
            self.assertIn("扫描未完成", self.page.note["text"])
        self.refresh()
        self.assertEqual(len(self.page.rows), 3)

    def test_deleted_leaf_retains_history(self):
        self.ui()
        self.paths[1].rename(self.base / "removed")
        self.refresh()
        self.assertEqual(len(self.page.album.entries), 2)
        self.assertNotIn("扫描未完成", self.page.tip["text"])
        self.assertEqual(self.snapshot(), self.before)

    def test_concurrent_recovery(self):
        self.lib._verify_pending = lambda p: False
        with ThreadPoolExecutor(2) as pool:
            tasks = [pool.submit(self.lib.scan, self.root) for _ in range(2)]
            self.assertEqual([f.result(timeout=5) for f in tasks], [1, 1])
        self.assertEqual(self.before, self.snapshot())
        self.assertEqual(self.hashes, self.fingerprint())
        self.assertTrue(ExportQueue(self.manager).paused)

    def test_studio_free_space_unavailable(self):
        self.ui(Studio)
        before = self.page.tree.get_children()
        self.assertEqual(len(before), 3)
        with patch("stream_pick.gui.studio.available", side_effect=OSError("private-diagnostic")):
            self.refresh()
            self.assertEqual(self.before, self.snapshot())
            self.assertNotIn("private-diagnostic", self.page.note["text"])
            self.assertIn("未知", self.page.stats["text"])
            self.assertIn("重试", self.page.note["text"])
            self.assertEqual(self.page.tree.get_children(), before)
        self.refresh()
        self.assertNotIn("未知", self.page.stats["text"])

    def test_file_permission_and_explicit_reselection(self):
        self.ui()
        self.page._toggle(1)
        original = Path.stat

        def denied(p, *args, **kwargs):
            if p == self.paths[1]:
                raise PermissionError("private-diagnostic")
            return original(p, *args, **kwargs)

        with patch.object(Path, "stat", denied):
            self.refresh(False)
            self.assertEqual(len(self.page.album.entries), 2)
            self.assertIn("重试", self.page.tip["text"])
            self.assertNotIn("private-diagnostic", self.page.tip["text"])
        self.refresh()
        self.assertEqual(self.page.checked, {0, 2})
        self.page._toggle(1)
        self.cycle(self.sub, False)
        self.assertEqual(self.page.checked, {0, 1, 2})

    def test_cancel_after_pending_probe(self):
        cancel = threading.Event()

        def abort(path, token):
            token.set()
            raise InterruptedError("cancelled")

        self.lib._verify_pending = abort
        with self.assertRaises(InterruptedError):
            self.lib.scan(self.root, cancel=cancel)
        self.assertEqual(self.snapshot(), self.before)
        self.assertEqual(self.fingerprint(), self.hashes)

    def test_healthy_sibling_and_recovery(self):
        self.ui()
        new = self.root / "fresh.mp4"
        new.write_bytes(b"fresh")
        late = self.sub / "later.mp4"
        late.write_bytes(b"late")
        scandir = os.scandir

        def partial(path):
            if path == str(self.sub) or path == self.sub:
                raise PermissionError("private-diagnostic")
            return scandir(path)

        with patch("os.scandir", partial):
            self.refresh()
            rows, pending, jobs = self.snapshot()
            self.assertEqual(len(rows), 4)
            self.assertEqual(rows[:3], self.before[0])
            self.assertEqual([pending, jobs], self.before[1:])
            self.assertEqual(rows[3][0], str(new))
            self.assertIn("扫描未完成", self.page.tip["text"])
        self.refresh()
        rows, pending, jobs = self.snapshot()
        self.assertEqual(len(rows), 5)
        self.assertEqual(rows[4][0], str(late))
        self.assertEqual(rows[:3], self.before[0])
        self.assertEqual([pending, jobs], self.before[1:])
        self.assertEqual(self.fingerprint(), self.hashes)
