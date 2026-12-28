"""Only synthetic, temporary resources. No native inference or external access."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from stream_pick import mediapipe_env as bridge


class PoseResourceTests(unittest.TestCase):
    def setUp(self):
        fixtures = ExitStack()
        self.addCleanup(fixtures.close)
        self.home = Path(fixtures.enter_context(tempfile.TemporaryDirectory()))
        self.package = self.home / "安装 目录" / "_internal" / "mediapipe"
        self.original = str(self.package / "python" / "solution_base.py")
        self.base = SimpleNamespace(__file__=self.original)
        self.pose = Mock()
        fixtures.enter_context(patch.dict(sys.modules, {
            "mediapipe.python": SimpleNamespace(solution_base=self.base),
            "mediapipe.python.solutions": SimpleNamespace(pose=self.pose),
        }))
        fixtures.enter_context(patch.object(bridge, "_cache", None))
        fixtures.enter_context(patch.object(bridge.sys, "platform", "win32"))
        self.short = fixtures.enter_context(patch.object(bridge, "_short_path", return_value=None))
        self.locs = fixtures.enter_context(patch.object(bridge, "_locations", return_value=[self.home]))
        for name in bridge._ASSETS:
            p = self.package / name
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(b"mock")
        fixtures.callback(self.cleanup)

    def cleanup(self):
        if bridge._cache:
            bridge._cache[1].cleanup()

    def test_missing_prevents_pose_download(self):
        (self.package / bridge._ASSETS[1]).write_bytes(b"")
        with self.assertRaisesRegex(bridge.PoseResourceError, "缺失"):
            bridge.create_pose(model_complexity=0)
        self.pose.Pose.assert_not_called()
        self.locs.assert_not_called()

    def test_no_writable_ascii_location(self):
        self.locs.return_value = [self.package]
        with self.assertRaisesRegex(bridge.PoseResourceError, "英文路径"):
            bridge.create_pose()
        self.pose.Pose.assert_not_called()
        self.assertEqual(self.base.__file__, self.original)

    def test_short_path_reuses_files(self):
        self.short.return_value = Path("S:/QA")
        self.pose.Pose.side_effect = lambda: Path(self.base.__file__).parents[2]
        self.assertEqual(bridge.create_pose(), self.short.return_value)
        self.locs.assert_not_called()
        self.assertEqual(self.base.__file__, self.original)

    def test_constructor_failure_restores_origin(self):
        self.short.return_value = Path("S:/QA")
        self.pose.Pose.side_effect = RuntimeError("test")
        with self.assertRaises(RuntimeError):
            bridge.create_pose()
        self.assertEqual(self.base.__file__, self.original)

    def test_parallel_initialization_copies_only_three_assets(self):
        if not str(self.home).isascii():
            self.skipTest("needs an ASCII temporary root")
        original_path = list(sys.path)
        self.pose.Pose.side_effect = lambda: Path(self.base.__file__).parents[2]
        with ThreadPoolExecutor(max_workers=4) as pool:
            paths = list(pool.map(lambda _: bridge.create_pose(), range(16)))
        self.assertEqual(len(set(paths)), 1)
        self.assertEqual(self.base.__file__, self.original)
        self.assertEqual(sys.path, original_path)
        self.locs.assert_called_once()
        self.assertEqual({p.relative_to(paths[0] / "mediapipe").as_posix()
                          for p in paths[0].rglob("*") if p.is_file()}, set(bridge._ASSETS))
        self.assertTrue(all((self.package / name).read_bytes() == b"mock" for name in bridge._ASSETS))

    def test_copy_error_leaves_no_partial_cache(self):
        if not str(self.home).isascii():
            self.skipTest("needs an ASCII temporary root")
        with patch.object(bridge.shutil, "copyfile", side_effect=PermissionError):
            with self.assertRaises(bridge.PoseResourceError):
                bridge.create_pose()
        self.assertFalse(list(self.home.glob("streampick-pose-*")))
        self.assertIsNone(bridge._cache)

    def test_ascii_fast_path(self):
        if not str(self.home).isascii():
            self.skipTest("needs an ASCII temporary root")
        path = self.home / "mediapipe"
        for name in bridge._ASSETS:
            file = path / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.write_bytes(b'x')
        self.assertEqual(bridge._resource_root(path), self.home)
        self.short.assert_not_called()
        self.locs.assert_not_called()

    @unittest.skipUnless(sys.platform == "win32", "Windows sharing semantics")
    def test_reclaim_only_verified_inactive_scratch(self):
        import shutil
        import os
        prefix = bridge._prefix(self.package)

        def fixture(suffix):
            path = self.home / (prefix + suffix)
            shutil.copytree(self.package, path / "mediapipe")
            return path

        active, orphan, mixed, changed, linked = map(fixture, ("active01", "orphan01", "mixed001", "change01", "linked01"))
        (mixed / "keep.txt").write_text("keep", encoding="utf8")
        (changed / "mediapipe" / bridge._ASSETS[1]).write_bytes(b"diff")
        os.link(linked / "mediapipe" / bridge._ASSETS[2], self.home / "protected")
        with (active / "mediapipe" / bridge._ASSETS[0]).open("rb"):
            bridge._reclaim(self.home, self.package)
            self.assertFalse(orphan.exists())
            for directory in (active, mixed, changed, linked):
                self.assertTrue(all((directory / "mediapipe" / p).is_file() for p in bridge._ASSETS))
        bridge._reclaim(self.home, self.package)
        self.assertFalse(active.exists())
        self.assertEqual((self.home / "protected").read_bytes(), b"mock")
        self.assertEqual((mixed / "keep.txt").read_text("utf8"), "keep")
        self.assertEqual((changed / "mediapipe" / bridge._ASSETS[1]).read_bytes(), b"diff")
