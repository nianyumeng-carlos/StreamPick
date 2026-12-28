"""Regression cases for sparse zoom, overlay and split-screen evidence."""
import unittest

from stream_pick.dance import DanceDetector, np


@unittest.skipIf(np is None, "NumPy required")
class SceneMotionTests(unittest.TestCase):
    def setUp(self):
        self.y, self.x = np.indices((126, 224))

    def surface(self, factor):
        x = (self.x - 112) * factor
        y = (self.y - 63) * factor
        return (92 + 19*np.cos(x/9) + 23*np.sin(y/7)).astype("float32")

    def score(self, old, new):
        delta = (new[::4, ::4] - old[::4, ::4]) / 255
        raw = float(np.abs(delta).mean())
        return raw, DanceDetector._scene_motion(old, new, delta, raw)

    def test_zoom_and_independent_motion(self):
        old, new = self.surface(1), self.surface(1.08)
        raw, reduced = self.score(old, new)
        self.assertGreater(raw, 0.02)
        self.assertLess(reduced, 0.003)
        new[28:94, 88:123] = 220
        self.assertGreater(self.score(old, new)[1], 0.025)

    def test_light_and_dark_sliding_cards(self):
        for value in (17, 210):
            old, new = self.surface(1), self.surface(1)
            old[20:74, 12:64] = value
            new[20:74, 34:86] = value
            raw, reduced = self.score(old, new)
            self.assertGreater(raw, 0.015)
            self.assertLessEqual(reduced, 0.009)
            delta = (new[::4, ::4] - old[::4, ::4]) / 255
            self.assertAlmostEqual(
                DanceDetector._scene_motion(old, new, delta, raw, tracked=True), raw
            )

    def test_independent_small_motion_survives_plain_torso(self):
        old, new = self.surface(1), self.surface(1)
        old[30:95, 40:86] = 219
        new[30:95, 60:106] = 219
        new[16:24, 124:132] = 19
        raw, reduced = self.score(old, new)
        self.assertAlmostEqual(reduced, raw)

    def test_only_compensate_one_pane(self):
        for x, boost in [(14, True), (96, False), (146, True)]:
            old = np.full((126, 224), 100, dtype="float32")
            new = old.copy()
            for y in (20, 84):
                new[y:y+16, x:x+16] = 190
                new[y:y+16, x+36:x+52] = 24
            raw, motion = self.score(old, new)
            if boost:
                self.assertGreater(motion, raw)
            else:
                self.assertAlmostEqual(motion, raw)
