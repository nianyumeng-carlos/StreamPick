import math
import tempfile
import time
import unittest
from dataclasses import replace
from pathlib import Path

from stream_pick.config import (
    GlobalSettings,
    RoomConfig,
    normalize_dance_sensitivity,
    normalize_record_mode,
)
from stream_pick.dance import (
    DANCE_SNAPSHOT_STALE_SECONDS,
    DANCE_THRESHOLDS,
    DanceDetector,
    DanceGate,
    DanceWatcher,
    pick_dance_quality,
)
from stream_pick.huya import parse_room_html
from stream_pick.logging_setup import setup_logging
from stream_pick.manager import RecorderManager
from tests import close_logging
from tests.test_manager import FIXTURES, FakeClient, FakeSession, wait_until

try:
    import numpy as np
except ImportError:  # pragma: no cover - 仅用于缺少依赖的环境
    np = None


class FakeWatcher:
    def __init__(self, manager, room_id, info, on_update):
        self.manager = manager
        self.room_id = room_id
        self.info = info
        self.on_update = on_update
        self.alive = False
        self.stop_reasons = []
        self.received = []
        self.reading = {
            "state": "watching",
            "dancing": False,
            "score": 0.0,
            "reason": "等待检测",
            "progress": 0.0,
            "running": True,
        }

    def start(self):
        self.alive = True

    def is_alive(self):
        return self.alive

    def stop(self, reason="stopped"):
        self.stop_reasons.append(reason)
        self.alive = False

    def snapshot(self):
        data = dict(self.reading)
        data["running"] = self.alive
        return data

    def on_info(self, info):
        self.received.append(info)
        self.info = info

    def publish(self, **changes):
        self.reading.update(changes)
        self.on_update(dict(self.reading))


class DanceHarness:
    def __init__(self, info, auto_record=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        setup_logging(self.root / "logs")
        self.client = FakeClient(info)
        self.sessions = []
        self.watchers = []
        self.events = []

        def session_factory(manager, room_id, initial_info):
            session = FakeSession(manager, room_id, initial_info)
            self.sessions.append(session)
            return session

        def watcher_factory(manager, room_id, initial_info, on_update):
            watcher = FakeWatcher(manager, room_id, initial_info, on_update)
            self.watchers.append(watcher)
            return watcher

        self.manager = RecorderManager(
            self.root / "config.json",
            client_factory=lambda proxy: self.client,
            session_factory=session_factory,
            watcher_factory=watcher_factory,
            event_hook=lambda kind, payload: self.events.append((kind, payload)),
            ffmpeg_finder=lambda preferred: Path(__import__("sys").executable),
        )
        self.manager.add_room(
            info,
            auto_record=auto_record,
            record_mode="dance",
        )

    def room(self):
        return self.manager.snapshot()["rooms"][0]

    def close(self):
        self.manager.shutdown(timeout=2.0)
        close_logging()
        self.tmp.cleanup()


class ConfigModeTests(unittest.TestCase):
    def test_record_mode_normalization_and_persistence(self):
        self.assertEqual(normalize_record_mode("仅跳舞时录制"), "dance")
        self.assertEqual(normalize_record_mode("dance"), "dance")
        self.assertEqual(normalize_record_mode("其它"), "always")
        room = RoomConfig.from_dict({"room_id": "660000", "record_mode": "仅跳舞"})
        self.assertIsNotNone(room)
        self.assertEqual(room.record_mode, "dance")

        settings = GlobalSettings.from_dict(
            {
                "dance_sensitivity": "高（更灵敏）",
                "dance_start_seconds": 1,
                "dance_stop_seconds": 999,
            }
        )
        self.assertEqual(settings.dance_sensitivity, "high")
        self.assertEqual(settings.dance_start_seconds, 2)
        self.assertEqual(settings.dance_stop_seconds, 300)
        self.assertEqual(normalize_dance_sensitivity("防误报"), "low")

    def test_detection_quality_is_lowest(self):
        info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )
        quality = pick_dance_quality(info)
        self.assertIsNotNone(quality)
        positive = [item for item in info.qualities if item.bitrate > 0]
        pool = positive or list(info.qualities)
        self.assertEqual(
            quality.bitrate, min(item.bitrate for item in pool)
        )


class DanceGateTests(unittest.TestCase):
    def test_hysteresis_start_and_stop(self):
        gate = DanceGate("normal", start_seconds=5, stop_seconds=25)
        high = DANCE_THRESHOLDS["normal"][0] + 0.1
        low = DANCE_THRESHOLDS["normal"][1] - 0.1
        self.assertEqual(gate.update(high, 0.0), "starting")
        self.assertEqual(gate.update(high, 4.0), "starting")
        self.assertAlmostEqual(gate.progress, 0.8, places=2)
        self.assertEqual(gate.update(high, 5.0), "dancing")
        self.assertTrue(gate.dancing)

        self.assertEqual(gate.update(low, 10.0), "dancing")
        self.assertEqual(gate.update(high, 20.0), "dancing")
        self.assertEqual(gate.update(low, 30.0), "dancing")
        self.assertEqual(gate.update(low, 55.0), "watching")
        self.assertFalse(gate.dancing)

    def test_interrupt_resets_starting_timer(self):
        gate = DanceGate("normal", start_seconds=5, stop_seconds=25)
        high = DANCE_THRESHOLDS["normal"][0] + 0.1
        gate.update(high, 0.0)
        gate.update(high, 3.0)
        gate.interrupt()
        self.assertEqual(gate.state, "watching")
        self.assertEqual(gate.update(high, 4.0), "starting")

    def test_default_tail_keeps_recording_through_short_breaks(self):
        gate = DanceGate()
        self.assertEqual(gate.stop_seconds, 180.0)
        high = DANCE_THRESHOLDS["normal"][0] + 0.1
        low = DANCE_THRESHOLDS["normal"][1] - 0.1
        gate.update(high, 0.0)
        self.assertEqual(gate.update(high, 5.0), "dancing")
        # 停止动作 10 秒后再次跳舞：状态始终是 dancing，不应结束录制。
        self.assertEqual(gate.update(low, 6.0), "dancing")
        self.assertEqual(gate.update(high, 16.0), "dancing")
        # 真正停舞超过 3 分钟才结束；休息 2 分钟仍然保持。
        self.assertEqual(gate.update(low, 20.0), "dancing")
        self.assertEqual(gate.update(low, 139.0), "dancing")
        self.assertEqual(gate.update(low, 200.0), "watching")


def _beat_audio_bytes():
    sample_rate = 16000
    duration = 4.0
    total = int(sample_rate * duration)
    t = np.arange(total) / sample_rate
    rng = np.random.default_rng(7)
    data = rng.normal(0, 0.03, total)
    for index in range(8):
        start = int(index * 0.5 * sample_rate)
        length = int(0.08 * sample_rate)
        envelope = np.exp(-np.linspace(0, 6, length))
        data[start : start + length] += rng.normal(0, 1, length) * envelope * 0.35
    data = np.clip(data, -1, 1)
    return (data * 32767).astype("<i2").tobytes()


def _upper_body(phase, *, animate, with_hips=False):
    points = {index: (0.5, 0.5, 0.0) for index in range(33)}
    points[0] = (0.5, 0.25, 1.0)
    points[11] = (0.4, 0.42, 1.0)
    points[12] = (0.6, 0.42, 1.0)
    points[13] = (0.34, 0.55, 0.9)
    points[14] = (0.66, 0.55, 0.9)
    points[15] = (0.28, 0.40, 0.9)
    points[16] = (0.72, 0.40, 0.9)
    if animate:
        sine = math.sin(phase)
        cosine = math.cos(phase)
        points[13] = (0.34 + 0.03 * sine, 0.55, 0.9)
        points[14] = (0.66 - 0.03 * sine, 0.55, 0.9)
        points[15] = (0.28 + 0.22 * sine, 0.38 + 0.18 * cosine, 0.9)
        points[16] = (0.72 - 0.22 * sine, 0.38 - 0.18 * cosine, 0.9)
        points[0] = (0.5 + 0.06 * sine, 0.25, 1.0)
    if with_hips:
        sway = 0.08 * math.sin(phase) if animate else 0.0
        points[23] = (0.43 + sway, 0.68, 0.8)
        points[24] = (0.57 + sway, 0.68, 0.8)
        # 自动“仅跳舞”模式现在要求能看到低置信度腿部的真实躯干/腿部动作，
        # 这里补上膝、踝点，模拟完整的站姿舞蹈。
        knee_sway = 0.06 * math.sin(phase) if animate else 0.0
        points[25] = (0.44 + knee_sway, 0.84, 0.8)
        points[26] = (0.56 + knee_sway, 0.84, 0.8)
        points[27] = (0.43 + knee_sway, 0.98, 0.8)
        points[28] = (0.57 + knee_sway, 0.98, 0.8)
    return points


@unittest.skipUnless(np is not None, "需要 numpy 才能运行跳舞检测测试")
class DetectorTests(unittest.TestCase):
    def _run_detector(self, animate, with_hips=False):
        from stream_pick.dance import DanceDetector

        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            detector.ingest_pose(
                _upper_body(phase, animate=animate, with_hips=with_hips),
                now - (23 - index) * 0.25,
            )
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        detector.close()
        return reading

    def test_periodic_upper_body_with_beats_scores_high(self):
        reading = self._run_detector(True, with_hips=True)
        self.assertGreater(reading.score, 0.6)
        self.assertGreater(reading.pose_score, 0.7)
        self.assertEqual(round(reading.bpm), 120)
        self.assertTrue(reading.pose_visible)

    def test_closeup_without_hips_does_not_trigger(self):
        reading = self._run_detector(True, with_hips=False)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)
        self.assertTrue(reading.pose_visible)

    def test_dance_with_feet_cropped_out_still_counts_as_body_motion(self):
        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            points = _upper_body(phase, animate=True, with_hips=True)
            # 竖屏/半身偏下的舞蹈构图常把脚踝裁出画面，脚踝置信度会很低。
            for joint_index in (27, 28):
                x, _y, _visibility = points[joint_index]
                points[joint_index] = (x, 1.10, 0.15)
            detector.ingest_pose(points, now - (23 - index) * 0.25)
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        detector.close()
        self.assertGreater(reading.score, 0.6)
        self.assertGreater(reading.pose_score, 0.7)
        self.assertTrue(reading.pose_body_visible)

    def test_closeup_with_only_low_confidence_legs_does_not_trigger(self):
        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            points = _upper_body(phase, animate=True, with_hips=True)
            # 模拟 673958 PK 连麦/圆形贴纸近景：髋部可见，但膝盖和脚踝
            # 只有 0.2~0.35 的媒体 Pipe 置信度（并非真实出现在画面里）。
            for joint_index in (25, 26, 27, 28):
                x, y, _visibility = points[joint_index]
                points[joint_index] = (x, y, 0.30)
            detector.ingest_pose(points, now - (23 - index) * 0.25)
        reading = detector.reading(now + 0.01)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)
        self.assertFalse(reading.pose_body_visible)

    def test_pk_grid_phantom_legs_with_high_confidence_do_not_trigger(self):
        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            points = _upper_body(phase, animate=True, with_hips=True)
            # 模拟 673958 顶部聊天栏/底部一排小头像分屏：头肩、髋、膝、踝
            # 都挤在画面底部一条窄带里，MediaPipe 却给出很高的置信度。
            # 膝盖和脚踝没有合理的纵向人体几何，不能当作真实腿部证据。
            points[11] = (0.40, 0.80, 0.90)
            points[12] = (0.60, 0.80, 0.90)
            points[23] = (0.44, 0.86, 0.90)
            points[24] = (0.56, 0.86, 0.90)
            points[25] = (0.45, 0.88, 0.90)
            points[26] = (0.55, 0.88, 0.90)
            points[27] = (0.44, 0.92, 0.90)
            points[28] = (0.56, 0.92, 0.90)
            detector.ingest_pose(points, now - (23 - index) * 0.25)
        reading = detector.reading(now + 0.01)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)
        self.assertFalse(reading.pose_body_visible)

    def test_static_person_with_music_does_not_score(self):
        reading = self._run_detector(False, with_hips=True)
        self.assertLess(reading.score, 0.2)
        self.assertLess(reading.pose_score, 0.2)

    def test_silent_audio_does_not_trigger_from_motion_alone(self):
        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(b"\x00\x00" * 16000)
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            detector.ingest_pose(
                _upper_body(phase, animate=True, with_hips=True),
                now - (23 - index) * 0.25,
            )
        reading = detector.reading(now + 0.01)
        self.assertEqual(reading.score, 0.0)
        self.assertIn("未检测到音频", reading.reason)
        detector.close()

    def test_pose_motion_without_music_beat_does_not_trigger(self):
        detector = DanceDetector(enable_pose=False)
        rng = np.random.default_rng(11)
        noise = np.clip(rng.normal(0, 0.03, 16000 * 4), -1, 1)
        detector.ingest_audio((noise * 32767).astype("<i2").tobytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            detector.ingest_pose(
                _upper_body(phase, animate=True, with_hips=True),
                now - (23 - index) * 0.25,
            )
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        self.assertGreater(reading.pose_score, 0.7)
        self.assertLess(reading.audio_score, 0.18)
        self.assertLess(reading.score, 0.2)
        self.assertIn("未检测到稳定的音乐节拍", reading.reason)
        detector.close()

    def test_global_light_does_not_trigger_recording(self):
        from types import SimpleNamespace
        for phantom in (False, True):
            detector = DanceDetector(enable_pose=False)
            self.addCleanup(detector.close)
            manager = SimpleNamespace(get_settings=GlobalSettings, get_room=lambda _: None)
            watcher = DanceWatcher(manager, "test", SimpleNamespace(streamer="test"))
            audio = _beat_audio_bytes()
            for i in range(40):
                t = 1 + i / 4
                frame = np.full((126, 224, 3), 110 + (i % 2) * 16, dtype=np.uint8)
                offset = i % 16 * 8000
                detector.ingest_audio(audio[offset:offset + 8000], t)
                detector.ingest_frame(frame, t)
                if phantom:
                    detector.ingest_pose(_upper_body(i*math.pi/2, animate=True, with_hips=True), t)
                reading = watcher._make_gate_reading(detector, t, True)
                self.assertFalse(reading.dancing)

    def test_pan_and_local_motion_are_distinct(self):
        previous = np.random.default_rng(9).uniform(70, 130, (32, 56)).astype(np.float32)
        for axis in (0, 1):
            current = np.roll(previous, -2, axis=axis)
            delta = (current - previous) / 255
            raw = float(np.abs(delta).mean())
            self.assertLess(DanceDetector._scene_motion(previous, current, delta, raw), .0025)
        current = previous + 14
        current[8:24, 37:50] -= 90
        delta = (current - previous) / 255
        self.assertGreater(DanceDetector._scene_motion(previous, current, delta,
                                                      float(np.abs(delta).mean())), .035)

    def test_panel_flash_and_off_axis_camera(self):
        rng = np.random.default_rng(55)
        previous = rng.uniform(52, 152, (126, 224)).astype(np.float32)
        for dx, dy in ((3, 0), (-4, 7), (2, -5)):
            current = np.roll(previous, (dy, dx), axis=(0, 1))
            delta = (current[::4, ::4] - previous[::4, ::4]) / 255
            motion = DanceDetector._scene_motion(previous, current, delta, float(np.abs(delta).mean()))
            self.assertLess(motion, .0025)
        current = previous.copy()
        current[:, 97:] += 22
        for local in (False, True):
            if local:
                current[30:92, 109:165] -= 98
            delta = (current[::4, ::4] - previous[::4, ::4]) / 255
            motion = DanceDetector._scene_motion(previous, current, delta, float(np.abs(delta).mean()))
            if local:
                self.assertGreater(motion, .035)
            else:
                self.assertLess(motion, .0025)

    def test_reused_gray_matches_original_loop_fingerprint(self):
        detector = DanceDetector(enable_pose=False)
        self.addCleanup(detector.close)
        rng = np.random.default_rng(77)
        for channels in (3, 4):
            frame = rng.integers(0, 256, (126, 224, channels), dtype=np.uint8)
            gray = frame[:, :, :3].astype(np.float32).mean(axis=2)
            expected = gray.reshape(18, 7, 32, 7).mean(axis=(1, 3)) / 255
            detector.ingest_frame(frame, 1.0)
            np.testing.assert_array_equal(detector._loop_features[-1], expected)

    def test_static_frames_suppress_phantom_pose(self):
        detector = DanceDetector(enable_pose=False)
        detector.ingest_audio(_beat_audio_bytes())
        now = time.monotonic()
        frame = np.zeros((126, 224, 3), dtype=np.uint8)
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            timestamp = now - (23 - index) * 0.25
            detector.ingest_frame(frame.copy(), timestamp)
            detector.ingest_pose(
                _upper_body(phase, animate=True, with_hips=True),
                timestamp,
            )
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        self.assertLess(reading.pose_score, 0.2)
        self.assertLess(reading.score, 0.2)
        detector.close()

    def test_pose_only_fallback_still_allows_moving_dance_without_beat(self):
        detector = DanceDetector(enable_pose=False)
        rng = np.random.default_rng(13)
        noise = np.clip(rng.normal(0, 0.03, 16000 * 4), -1, 1)
        detector.ingest_audio((noise * 32767).astype("<i2").tobytes())
        now = time.monotonic()
        for index in range(24):
            phase = 2 * math.pi * 1.0 * (index * 0.25)
            timestamp = now - (23 - index) * 0.25
            frame = np.zeros((126, 224, 3), dtype=np.uint8)
            left = 20 + (index * 37) % 160
            frame[24:102, left : left + 28] = 235
            detector.ingest_frame(frame, timestamp)
            detector.ingest_pose(
                _upper_body(phase, animate=True, with_hips=True),
                timestamp,
            )
        reading = None
        for _ in range(4):
            reading = detector.reading(now + 0.01)
        self.assertLess(reading.audio_score, 0.18)
        self.assertGreater(reading.score, 0.5)
        self.assertIn("音乐节拍不可用", reading.reason)
        detector.close()


@unittest.skipUnless(np is not None, "需要 numpy 才能运行跳舞检测测试")
class CroppedTorsoTests(unittest.TestCase):
    """用合成画面和姿态覆盖膝盖出画的构图。"""

    def run_sequence(self, mode="dance", frames=38, watcher=None):
        detector = DanceDetector(enable_pose=False)
        self.addCleanup(detector.close)
        gate = watcher._gate if watcher else DanceGate("low", 5, 300)
        audio = _beat_audio_bytes()
        for i in range(frames):
            t = 1 + i / 4
            phase = i * math.pi / 2
            points = _upper_body(phase, animate=True, with_hips=True)
            dx = 0.052 * math.sin(phase)
            if mode == "moderate":
                dx = 0.018 * math.sin(phase + 0.12 * math.cos(i))
            elif mode == "hands":
                dx = 0.0
            elif mode == "drift":
                dx = 0.0025 * i
            elif mode == "lean":
                dx = 0.08 * math.sin(i * math.pi / (frames - 1))
            for k in (11, 12):
                x, _, _ = points[k]
                points[k] = (x + (dx if mode == "pan" else 0), 0.39, 0.99)
            for k in (23, 24):
                x = 0.43 if k == 23 else 0.57
                points[k] = (x + dx, 0.89, 0.3 if mode == "hidden" else 0.86)
            for k in (25, 26, 27, 28):
                points[k] = (0.50, 0.92 if mode == "seated" else 1.26, 0.21)
            if mode == "transition" and i < 10:
                points[25] = (0.43 + dx, 0.97, 0.95)
                points[26] = (0.57 + dx, 0.97, 0.95)
            frame = np.zeros((126, 224, 3), dtype=np.uint8)
            # 分别模拟上半身动作与腰部的真实画面变化。
            left = 58 + int(36 * math.cos(phase))
            frame[24:74, left:left + 35] = 180
            center = 112 + int(224 * dx)
            if mode != "still_waist":
                frame[89:125, center - 15:center + 15] = 210
            if mode == "flash":
                frame[:] = 130 if i % 2 else 110
            if mode != "silent" and i % 4 == 0:
                detector.ingest_audio(audio, t)
            detector.ingest_frame(frame, t)
            detector.ingest_pose(points, t)
            if watcher is not None:
                reading = watcher._make_gate_reading(detector, t, True)
                watcher._publish(reading, True)
            else:
                reading = detector.reading(t)
                gate.update(reading.score, t)
        return detector, reading, gate, t

    def test_thigh_crop_confirms_with_conservative_settings(self):
        _, result, gate, _ = self.run_sequence()
        self.assertFalse(result.pose_body_visible)
        self.assertGreater(result.cropped_torso_score, 0.7)
        self.assertGreater(result.pose_score, 0.7)
        self.assertGreater(result.score, 0.64)
        self.assertIn("躯干", result.reason)
        self.assertTrue(gate.dancing)

    def test_knees_leaving_frame_preserves_the_same_dancers_motion(self):
        _, before, _, _ = self.run_sequence("transition", frames=10)
        self.assertTrue(before.pose_body_visible)
        self.assertEqual(before.cropped_torso_score, 0.0)
        _, after, _, _ = self.run_sequence("transition", frames=16)
        self.assertFalse(after.pose_body_visible)
        self.assertGreater(after.cropped_torso_score, 0.7)

    def test_moderate_repeated_sway_and_target_change(self):
        detector, reading, gate, t = self.run_sequence("moderate")
        self.assertTrue(gate.dancing)
        self.assertGreater(reading.cropped_torso_score, 0.65)
        # 模拟 PK 分屏里跟踪对象跳到另一侧，旧的摆动证据必须失效。
        points = _upper_body(0, animate=False)
        points[11], points[12] = (0.1, 0.39, 1.0), (0.3, 0.39, 1.0)
        detector.ingest_pose(points, t + 0.25)
        self.assertFalse(detector._cropped.samples)
        self.assertEqual(detector.reading(t + 0.25).cropped_torso_score, 0.0)

    def test_crop_detection_starts_a_recording_session(self):
        info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )
        harness = DanceHarness(info)
        self.addCleanup(harness.close)
        self.assertTrue(wait_until(lambda: harness.watchers))
        harness.manager.update_room("660000", detection={
            "dance_sensitivity": "low", "dance_start_seconds": 5, "dance_stop_seconds": 300,
        })
        fake = harness.watchers[0]
        watcher = DanceWatcher(harness.manager, "660000", info, lambda data: fake.publish(**data))
        _, result, gate, _ = self.run_sequence(watcher=watcher)
        self.assertEqual((gate.start_threshold, gate.stop_seconds), (0.64, 300))
        self.assertTrue(result.dancing)
        self.assertTrue(wait_until(lambda: harness.room()["is_recording"]))
        self.assertEqual(len(harness.sessions), 1)

    def test_cropped_gate_rejects_insufficient_evidence(self):
        for mode in ("hands", "hidden", "seated", "still_waist", "flash", "pan", "drift", "lean", "silent"):
            with self.subTest(mode=mode):
                _, result, gate, _ = self.run_sequence(mode, frames=20)
                self.assertEqual(result.cropped_torso_score, 0.0)
                self.assertLess(result.score, 0.20)
                self.assertIsNone(gate.above_since)

    def test_crop_stale_cut_and_reconnect_discard_motion(self):
        detector, _, _, t = self.run_sequence(frames=20)
        self.assertGreater(detector.reading(t).cropped_torso_score, 0.7)
        self.assertEqual(detector.reading(t + 1).cropped_torso_score, 0.0)
        detector.ingest_frame(np.full((126, 224, 3), 255, dtype=np.uint8), t + 1.25)
        self.assertFalse(detector._cropped.samples)
        detector, _, _, _ = self.run_sequence(frames=20)
        detector.reset_buffers()
        self.assertFalse(detector._cropped.samples)

    def test_crop_cannot_override_loop_suppression(self):
        detector, _, _, t = self.run_sequence(frames=20)
        detector._loop_detected = True
        result = detector.reading(t)
        self.assertEqual(result.score, 0.0)
        self.assertEqual(result.cropped_torso_score, 0.0)


@unittest.skipUnless(np is not None, "需要 numpy 才能运行跳舞检测测试")
class LoopDetectorTests(unittest.TestCase):
    @staticmethod
    def _moving_frame(index: int, period: int) -> "np.ndarray":
        frame = np.zeros((126, 224, 3), dtype=np.uint8)
        phase = (index % period) / max(1, period - 1)
        left = int(20 + phase * 180)
        frame[24:102, left : left + 24] = 235
        frame[:8, :] = (index * 7) % 256
        return frame

    def test_short_looping_replay_is_detected_and_suppresses_score(self):
        detector = DanceDetector(enable_pose=False)
        period = 48  # 4 fps -> 12 秒循环周期
        reading = None
        for index in range(88):
            now = index / 4.0
            detector.ingest_frame(self._moving_frame(index, period), now)
            reading = detector.reading(now + 0.001)
        self.assertIsNotNone(reading)
        self.assertTrue(reading.loop_detected)
        self.assertAlmostEqual(reading.loop_period, 12.0, delta=0.6)
        self.assertEqual(reading.score, 0.0)
        self.assertIn("循环重播", reading.reason)
        detector.close()

    def test_non_repeating_motion_is_not_flagged_as_loop(self):
        detector = DanceDetector(enable_pose=False)
        reading = None
        for index in range(80):
            frame = np.zeros((126, 224, 3), dtype=np.uint8)
            left = 10 + (index * 11) % 180
            frame[30:96, left : left + 32] = 220
            frame[:10, :] = (index * 13) % 256
            now = index / 4.0
            detector.ingest_frame(frame, now)
            reading = detector.reading(now + 0.001)
        self.assertIsNotNone(reading)
        self.assertFalse(reading.loop_detected)
        detector.close()

    def test_hard_cut_clears_visual_motion(self):
        detector = DanceDetector(enable_pose=False)
        base = np.zeros((126, 224, 3), dtype=np.uint8)
        first = base.copy()
        first[30:96, 20:50] = 230
        second = base.copy()
        second[30:96, 27:57] = 230
        detector.ingest_frame(first, 0.0)
        detector.ingest_frame(second, 0.25)
        before = detector.reading(0.26)
        self.assertGreater(before.visual_score, 0.02)
        cut = np.full((126, 224, 3), 210, dtype=np.uint8)
        detector.ingest_frame(cut, 0.5)
        after = detector.reading(0.51)
        self.assertLess(after.visual_score, 0.01)
        self.assertLess(after.motion_score, 0.01)
        detector.close()


class ManagerDanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.live_info = parse_room_html(
            (FIXTURES / "huya_660000_live.html").read_text(encoding="utf-8-sig"),
            input_ref="660000",
        )

    def test_waits_for_dance_then_records_and_stops(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            self.assertTrue(watcher.is_alive())
            self.assertFalse(harness.room()["is_recording"])
            room = harness.room()
            self.assertTrue(room["dance_mode"])
            self.assertEqual(room["record_mode"], "dance")
            self.assertEqual(room["dance"]["state"], "watching")
            time.sleep(0.4)
            self.assertEqual(harness.sessions, [])

            watcher.publish(
                state="dancing",
                dancing=True,
                score=0.8,
                reason="检测到跳舞",
            )
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(harness.room()["dance_dancing"])

            watcher.publish(
                state="watching",
                dancing=False,
                score=0.1,
                reason="等待检测",
            )
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["dance_stopped"])

            # 停止跳舞后继续观察，但不应自动重新录制
            time.sleep(0.3)
            self.assertEqual(len(harness.sessions), 1)
            self.assertTrue(watcher.is_alive())

            # 再次检测到跳舞后自动重新开始
            watcher.publish(
                state="dancing",
                dancing=True,
                score=0.9,
                reason="检测到跳舞",
            )
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 2))
        finally:
            harness.close()

    def test_manual_start_overrides_dance_observation(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            harness.manager.start_recording("660000")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(wait_until(lambda: not watcher.is_alive()))
            self.assertEqual(watcher.stop_reasons, ["paused"])

            harness.manager.stop_recording("660000")
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["manual"])
            self.assertFalse(harness.room()["manual_force"])
            time.sleep(0.3)
            self.assertEqual(len(harness.sessions), 1)
        finally:
            harness.close()

    def test_stale_dance_snapshot_stops_recording(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            watcher.publish(
                state="dancing",
                dancing=True,
                score=0.9,
                reason="检测到跳舞",
            )
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            worker = harness.manager._workers["660000"]
            worker._dance_snapshot_at -= DANCE_SNAPSHOT_STALE_SECONDS + 5.0
            self.assertTrue(wait_until(lambda: not harness.room()["is_recording"]))
            self.assertEqual(harness.sessions[0].stop_reasons, ["dance_stopped"])
        finally:
            harness.close()

    def test_switch_to_always_starts_recording(self):
        harness = DanceHarness(self.live_info)
        try:
            self.assertTrue(wait_until(lambda: harness.watchers))
            watcher = harness.watchers[0]
            time.sleep(0.3)
            self.assertEqual(harness.sessions, [])

            harness.manager.update_room("660000", record_mode="always")
            self.assertTrue(wait_until(lambda: len(harness.sessions) == 1))
            self.assertTrue(harness.room()["is_recording"])
            self.assertTrue(wait_until(lambda: not watcher.is_alive()))
            self.assertFalse(harness.room()["dance_mode"])
        finally:
            harness.close()

    def test_offline_room_does_not_start_watcher(self):
        offline = replace(
            self.live_info,
            status="offline",
            lines=[],
            qualities=[],
            live_id="",
        )
        harness = DanceHarness(offline)
        try:
            self.assertTrue(wait_until(lambda: harness.room()["status"] == "offline"))
            time.sleep(0.4)
            self.assertEqual(harness.watchers, [])
            self.assertEqual(harness.sessions, [])
        finally:
            harness.close()


if __name__ == "__main__":
    unittest.main()
