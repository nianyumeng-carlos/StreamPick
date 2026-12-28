"""跳舞检测：低画质检测流 + 音频节拍 + 人体动作。

检测时不写盘。可选的短时预录仅在正式开录后保存为独立文件。确认跳舞后由
RoomWorker 启动正常的 RecorderSession 进行高画质录制。
"""

from __future__ import annotations

import logging
import math
import subprocess
import threading
import time
from collections import deque
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from .config import GlobalSettings, RoomConfig, normalize_proxy
from .ffmpeg_utils import http_header_args
from .huya import DEFAULT_UA, HUYA_HOME, StreamCandidate, build_candidates
from .media import safe_diagnostic
from .mediapipe_env import PoseResourceError, create_pose
from .models import QualityOption, RoomInfo

try:  # 检测依赖体积较大，缺失时让普通录制仍可使用
    import numpy as np
except Exception:  # pragma: no cover - 取决于运行环境
    np = None  # type: ignore[assignment]

log = logging.getLogger("stream_pick")

DANCE_SENSITIVITIES = ("low", "normal", "high")
DANCE_SENSITIVITY_LABELS = {
    "low": "低（防误报）",
    "normal": "标准（推荐）",
    "high": "高（更灵敏）",
}
# (开始阈值, 停止阈值)。开始和停止阈值分离，避免分数在临界附近抖动。
DANCE_THRESHOLDS = {
    "low": (0.64, 0.48),
    "normal": (0.54, 0.38),
    "high": (0.44, 0.30),
}
DEFAULT_DANCE_START_SECONDS = 5
DEFAULT_DANCE_STOP_SECONDS = 180

DETECT_VIDEO_WIDTH = 224
DETECT_VIDEO_HEIGHT = 126
DETECT_VIDEO_FPS = 4.0
DETECT_AUDIO_RATE = 16000
DETECT_RECONNECT_INTERVAL = 1.0

# 画面硬切判定：4fps 采样下，普通舞蹈动作很少会让全画面平均变化超过 0.16，
# 但换镜/广告切换/录播剪辑跳转可以轻松达到 0.2~0.4。
CUT_FRAME_DIFF = 0.16

# 姿态必须由真实画面变化佐证：空椅、靠垫、碗桌等静态物体上，MediaPipe
# 轻量模型偶尔会给出高置信度但前后跳动的“幻影人体”。如果画面本身几乎
# 不动，这种姿态不能计入舞蹈评分；没有音乐节拍时也要有足够的画面运动
# 才允许凭躯干/腿部动作触发（正常跳舞时画面运动分数通常远高于 0.25）。
DANCE_POSE_MIN_MOTION = 0.05
DANCE_POSE_ONLY_MIN_MOTION = 0.25

# 循环重播检测：录播轮播/本地播放器循环时，画面会在数秒后近乎逐像素重复。
LOOP_FEATURE_WIDTH = 32
LOOP_FEATURE_HEIGHT = 18
LOOP_MIN_LAG_SECONDS = 5.0
LOOP_MAX_LAG_SECONDS = 120.0
LOOP_WINDOW_SECONDS = 4.0
LOOP_CHECK_INTERVAL_SECONDS = 1.0
LOOP_MIN_ACTIVITY = 0.006
LOOP_MAX_MEAN_DIFF = 0.02
LOOP_FRAME_MATCH_DIFF = 0.04
LOOP_MATCH_FRACTION = 0.85
LOOP_CONFIRMATIONS = 2
LOOP_HOLD_SECONDS = 20.0

# 检测流断开后最多等待这么久；超过后不再保留“正在跳舞”状态，
# 避免检测流已失效而录制因为旧状态一直持续。
DANCE_DISCONNECT_GRACE_MIN = 10.0
DANCE_DISCONNECT_GRACE_MAX = 30.0
DANCE_SNAPSHOT_STALE_SECONDS = 10.0


def dance_available() -> bool:
    """检测基础依赖是否可用。"""
    return np is not None


def normalize_sensitivity(value: Any) -> str:
    text = str(value or "").strip().lower()
    aliases = {
        "低": "low",
        "防误报": "low",
        "标准": "normal",
        "normal": "normal",
        "中": "normal",
        "高": "high",
        "灵敏": "high",
    }
    return aliases.get(text, text if text in DANCE_SENSITIVITIES else "normal")


def _ramp(value: float, low: float, high: float) -> float:
    if high <= low:
        return 1.0 if value >= high else 0.0
    return max(0.0, min(1.0, (value - low) / (high - low)))


def _smoothstep(value: float, low: float, high: float) -> float:
    t = _ramp(value, low, high)
    return t * t * (3.0 - 2.0 * t)


def pick_dance_quality(info: RoomInfo) -> QualityOption | None:
    """检测流使用最低可用画质。"""
    if not info.qualities:
        return None
    with_bitrate = [item for item in info.qualities if item.bitrate > 0]
    pool = with_bitrate or list(info.qualities)
    return min(pool, key=lambda item: (item.bitrate, item.codec_type))


def build_detection_command(
    ffmpeg_path: Path | str,
    url: str,
    mode: str,
    proxy: str = "",
    *,
    headers: dict[str, str] | None = None,
    video_width: int = DETECT_VIDEO_WIDTH,
    video_height: int = DETECT_VIDEO_HEIGHT,
    video_fps: float = DETECT_VIDEO_FPS,
    audio_rate: int = DETECT_AUDIO_RATE,
    read_timeout_seconds: int = 20,
) -> list[str]:
    """构造只输出分析信号的 FFmpeg 命令，不会写入任何文件。"""
    if mode not in ("video", "audio"):
        raise ValueError(f"未知检测模式：{mode}")
    cmd = [
        str(ffmpeg_path),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-nostdin",
    ]
    if proxy:
        cmd.extend(["-http_proxy", proxy])
    cmd.extend(
        http_header_args(
            headers,
            default_user_agent=DEFAULT_UA,
            default_referer=HUYA_HOME,
        )
    )
    cmd.extend(
        [
            "-rw_timeout",
            str(max(5, int(read_timeout_seconds)) * 1_000_000),
            "-i",
            url,
        ]
    )
    if mode == "video":
        cmd.extend(
            [
                "-an",
                "-sn",
                "-dn",
                "-vf",
                f"fps={video_fps:g},scale={video_width}:{video_height}:flags=area",
                "-pix_fmt",
                "rgb24",
                "-f",
                "rawvideo",
                "pipe:1",
            ]
        )
    else:
        cmd.extend(
            [
                "-vn",
                "-sn",
                "-dn",
                "-ac",
                "1",
                "-ar",
                str(audio_rate),
                "-f",
                "s16le",
                "pipe:1",
            ]
        )
    return cmd


@dataclass
class DanceReading:
    """一次跳舞检测结果。"""

    state: str = "watching"  # connecting | watching | starting | dancing | reconnecting | stopped
    dancing: bool = False
    score: float = 0.0
    audio_score: float = 0.0
    pose_score: float = 0.0
    motion_score: float = 0.0
    visual_score: float = 0.0
    bpm: float = 0.0
    reason: str = ""
    pose_visible: bool = False
    pose_available: bool = False
    progress: float = 0.0
    tail_remaining: float | None = None
    connected: bool = False
    updated_at: float = 0.0
    pose_speed: float = 0.0
    pose_amplitude: float = 0.0
    pose_periodicity: float = 0.0
    pose_activity: float = 0.0
    pose_arm_amp: float = 0.0
    pose_body_amp: float = 0.0
    pose_leg_amp: float = 0.0
    pose_body_visible: bool = False
    pose_generic_sync: float = 0.0
    pose_beat_sync: float = 0.0
    loop_detected: bool = False
    loop_period: float = 0.0
    cropped_torso_score: float = 0.0
    gate_opening: tuple[float, float, float] | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class DanceGate:
    """跳舞状态机：连续高分后才触发，持续低分一段时间后才停止。"""

    def __init__(
        self,
        sensitivity: str = "normal",
        start_seconds: float = DEFAULT_DANCE_START_SECONDS,
        stop_seconds: float = DEFAULT_DANCE_STOP_SECONDS,
    ) -> None:
        self.sensitivity = normalize_sensitivity(sensitivity)
        self.start_seconds = max(0.2, float(start_seconds))
        self.stop_seconds = max(0.2, float(stop_seconds))
        self.start_threshold, self.stop_threshold = DANCE_THRESHOLDS[self.sensitivity]
        self.state = "watching"
        self.above_since: float | None = None
        self.below_since: float | None = None
        self.since = 0.0
        self.opening = None
        self._last_now = 0.0
        self._paused_at: float | None = None

    @property
    def dancing(self) -> bool:
        return self.state == "dancing"

    @property
    def progress(self) -> float:
        if self.state != "starting" or self.above_since is None:
            return 0.0
        elapsed = max(0.0, self._last_now - self.above_since)
        return min(1.0, elapsed / self.start_seconds)

    def configure(self, sensitivity: str, start_seconds: float, stop_seconds: float) -> None:
        sensitivity = normalize_sensitivity(sensitivity)
        start_seconds = max(0.2, float(start_seconds))
        stop_seconds = max(0.2, float(stop_seconds))
        if (
            sensitivity == self.sensitivity
            and start_seconds == self.start_seconds
            and stop_seconds == self.stop_seconds
        ):
            return
        self.sensitivity = sensitivity
        self.start_seconds = start_seconds
        self.stop_seconds = stop_seconds
        self.start_threshold, self.stop_threshold = DANCE_THRESHOLDS[sensitivity]
        if not self.dancing:
            self.above_since = None
            self.below_since = None
            if self.state == "starting":
                self.state = "watching"

    def update(self, score: float, now: float) -> str:
        if self._paused_at is not None and self.below_since is not None:
            self.below_since += max(0., now - self._paused_at)
        self._paused_at = None
        self._last_now = now
        if self.state != "dancing":
            if score >= self.start_threshold:
                if self.above_since is None:
                    self.above_since = now
                if now - self.above_since >= self.start_seconds:
                    self.state = "dancing"
                    self.opening = (score, self.start_threshold, self.start_seconds)
                    self.since = now
                    self.above_since = None
                    self.below_since = None
                else:
                    self.state = "starting"
            else:
                self.above_since = None
                self.state = "watching"
        else:
            if score < self.stop_threshold:
                if self.below_since is None:
                    self.below_since = now
                if now - self.below_since >= self.stop_seconds:
                    self.state = "watching"
                    self.opening = None
                    self.since = now
                    self.above_since = None
                    self.below_since = None
            else:
                self.below_since = None
        return self.state

    def interrupt(self) -> None:
        """短断流时冻结收尾计时，开始确认必须重新累计。"""
        self.above_since = None
        if self.below_since is not None and self._paused_at is None:
            self._paused_at = self._last_now
        if self.state == "starting":
            self.state = "watching"

    def reset(self, now: float | None = None) -> None:
        self.opening = None
        self._paused_at = None
        """立即回到未跳舞状态（循环重播、检测流长时间失效时使用）。"""
        self.state = "watching"
        self.above_since = None
        self.below_since = None
        if now is not None:
            self._last_now = float(now)
            self.since = float(now)


class _CroppedTorso:
    """膝盖在画面下缘之外时，用肩、髋与腰部实际画面变化交叉验证。"""

    def __init__(self) -> None:
        # 每帧只保留时间、髋中心、肩髋相对位移与腰部运动量。
        self.samples: deque[tuple[float, ...]] = deque(maxlen=32)
        self.last_crop = -math.inf

    def clear(self) -> None:
        self.samples.clear()
        self.last_crop = -math.inf

    def observe(
        self,
        now: float,
        points: Mapping[int, Sequence[float]],
        frame_delta: Any,
        legs_visible: bool,
    ) -> None:
        if frame_delta is None or any(
            points.get(i) is None for i in (11, 12, 23, 24, 25, 26)
        ):
            return
        upper = [points[i] for i in (11, 12, 23, 24)]
        if any(
            len(p) < 3 or not (p[2] >= 0.55 and 0.02 < p[0] < 0.98 and 0 < p[1] <= 1.02)
            for p in upper
        ):
            return
        sx, sy = ((upper[0][i] + upper[1][i]) / 2 for i in (0, 1))
        hx, hy = ((upper[2][i] + upper[3][i]) / 2 for i in (0, 1))
        height = hy - sy
        if height < 0.20 or hy < 0.62 or abs(sx - hx) > 0.20:
            return
        # 膝盖进出画面时保留同一人的连续轨迹。只有两膝均在下缘或
        # 画外才能走裁切分支，绝不把外推的坐标当作腿部动作。
        if not legs_visible:
            if not all(len(points[i]) >= 2 and points[i][1] >= 0.98 for i in (25, 26)):
                return
        # 扣除全图亮度变化，避免灯光闪烁被当作腰部运动。
        h, w = frame_delta.shape
        region = frame_delta[
            int((hy - 0.14) * h):int((hy + 0.07) * h),
            max(0, int((hx - 0.13) * w)):int((hx + 0.13) * w),
        ]
        if not region.size:
            return
        energy = float(np.abs(region - np.median(frame_delta)).mean())
        if self.samples:
            t, x, y, *_ = self.samples[-1]
            if now - t > 0.85 or math.hypot(hx - x, hy - y) > 0.22:
                self.clear()
        if not legs_visible:
            self.last_crop = now
        self.samples.append((now, hx, hy, hx - sx, height, energy))

    @staticmethod
    def _swing(values: Sequence[float]) -> float:
        # 剔除孤立跳点。扣掉最长的一次正向和反向移动后，仍有足够
        # 的往复位移才算摆动，避免把一次侧倾或单向移动计入。
        ordered = sorted(values)
        low, high = ordered[1], ordered[-2]
        travel = run = forward = backward = 0.0
        previous = min(high, max(low, values[0]))
        for value in values[1:]:
            current = min(high, max(low, value))
            step = current - previous
            run = step if run * step < 0 else run + step
            forward = max(forward, run)
            backward = max(backward, -run)
            travel += abs(step)
            previous = current
        return min(high - low, max(0.0, travel - forward - backward))

    def score(self, now: float) -> float:
        while self.samples and now - self.samples[0][0] > 5:
            self.samples.popleft()
        if (
            len(self.samples) < 11 or now - self.last_crop > 0.75
            or self.samples[-1][0] - self.samples[0][0] < 2.75
        ):
            return 0.0
        _, xs, ys, lean, height, energy = zip(*self.samples)
        mid = len(energy) // 2
        if min(np.median(energy[:mid]), np.median(energy[mid:])) < 0.018:
            return 0.0
        # 按检测图宽高比折算为画面宽度的比例。髋中心与肩髋相对位置
        # 都要反复变化，整幅平移或只挥手无法单独满足要求。
        aspect = DETECT_VIDEO_HEIGHT / DETECT_VIDEO_WIDTH
        hips = math.hypot(self._swing(xs), aspect * self._swing(ys))
        relative = math.hypot(self._swing(lean), aspect * self._swing(height))
        return min(_ramp(hips, 0.014, 0.038), _ramp(relative, 0.010, 0.030))


class DanceDetector:
    """融合音频节拍、姿态周期性和画面运动量计算跳舞分数。"""

    JOINT_MIN_VISIBILITY = 0.35
    LEG_MIN_VISIBILITY = 0.50
    POSE_MAX_GAP_SECONDS = 0.75
    POSE_SCALE_JUMP_RATIO = 0.65
    POSE_ANCHOR_JUMP = 0.15
    MIN_TORSO_DROP = 0.07
    MIN_KNEE_DROP = 0.03
    MIN_ANKLE_DROP = 0.10

    # 关节权重：手腕和手臂动作占主导，头肩/髋部/腿部辅助。
    # 常规路径要求可信的腿部几何。大腿裁切另由 _CroppedTorso 确认。
    JOINT_WEIGHTS = {
        0: 0.15,
        11: 0.25,
        12: 0.25,
        13: 0.35,
        14: 0.35,
        15: 0.90,
        16: 0.90,
        23: 0.20,
        24: 0.20,
        25: 0.20,
        26: 0.20,
        27: 0.25,
        28: 0.25,
    }
    MAX_JOINTS = 33
    SIGNAL_MIN_RANGE = {
        "wrist_l_x": 0.07,
        "wrist_l_y": 0.07,
        "wrist_r_x": 0.07,
        "wrist_r_y": 0.07,
        "elbow_l_x": 0.05,
        "elbow_l_y": 0.05,
        "elbow_r_x": 0.05,
        "elbow_r_y": 0.05,
        "shoulder_l_x": 0.035,
        "shoulder_l_y": 0.035,
        "shoulder_r_x": 0.035,
        "shoulder_r_y": 0.035,
        "shoulder_x": 0.035,
        "shoulder_y": 0.035,
        "hip_l_x": 0.035,
        "hip_l_y": 0.035,
        "hip_r_x": 0.035,
        "hip_r_y": 0.035,
        "hip_x": 0.035,
        "hip_y": 0.035,
        "knee_l_x": 0.05,
        "knee_l_y": 0.05,
        "knee_r_x": 0.05,
        "knee_r_y": 0.05,
        "ankle_l_x": 0.06,
        "ankle_l_y": 0.06,
        "ankle_r_x": 0.06,
        "ankle_r_y": 0.06,
        "head_x": 0.045,
        "head_y": 0.045,
        "speed": 0.30,
    }

    def __init__(
        self,
        *,
        video_fps: float = DETECT_VIDEO_FPS,
        audio_rate: int = DETECT_AUDIO_RATE,
        enable_pose: bool = True,
        pose_impl: Any = None,
    ) -> None:
        self.video_fps = float(video_fps)
        self.audio_rate = int(audio_rate)
        self._lock = threading.RLock()
        self._audio_chunks: deque[Any] = deque()
        self._audio_samples = 0
        self._max_audio_samples = self.audio_rate * 8
        self._signals: dict[str, deque[tuple[float, float]]] = {
            name: deque(maxlen=160) for name in self.SIGNAL_MIN_RANGE
        }
        self._last_pose: dict[int, tuple[float, float]] | None = None
        self._last_pose_time = 0.0
        self._pose_legs_visible = False
        self._last_shoulder: tuple[float, float, float, float] | None = None
        self._last_frame_gray = None
        self._frame_delta = None
        self._cropped = _CroppedTorso()
        self._last_frame_time = 0.0
        self._last_audio_time = 0.0
        self._pose_speed = 0.0
        self._motion_score = 0.0
        self._score_ema = 0.0
        self._audio_ema = 0.0
        self._visual_ema = 0.0
        self._pose_body_ema = 0.0
        self._loop_features: deque[Any] = deque(
            maxlen=int(
                round(
                    (LOOP_MAX_LAG_SECONDS + LOOP_WINDOW_SECONDS + 4.0)
                    * self.video_fps
                )
            )
        )
        self._loop_detected = False
        self._loop_period = 0.0
        self._loop_last_seen = 0.0
        self._last_loop_check = -1e9
        self._loop_candidate_frames = 0
        self._loop_candidate_count = 0
        self._pose = None
        self._pose_available = False
        self.pose_error = None
        if enable_pose and np is not None:
            self._create_pose(pose_impl)

    # ------------------------------------------------------------- mediapipe
    def _create_pose(self, pose_impl: Any) -> None:
        if pose_impl is None:
            try:
                self._pose = create_pose(
                    static_image_mode=False,
                    model_complexity=0,
                    smooth_landmarks=True,
                    enable_segmentation=False,
                    min_detection_confidence=0.5,
                    min_tracking_confidence=0.5,
                )
                self._pose_available = True
            except Exception as exc:  # noqa: BLE001 - 依赖不可用时退回画面运动判断
                self.pose_error = str(exc) if isinstance(exc, PoseResourceError) else None
                log.warning("MediaPipe Pose 不可用，跳舞检测将退回画面运动判断：%s",
                            self.pose_error or type(exc).__name__)
                self._pose = None
                self._pose_available = False
            return
        if callable(pose_impl):
            try:
                self._pose = pose_impl()
                self._pose_available = self._pose is not None
            except Exception as exc:  # noqa: BLE001
                log.debug("姿态检测器初始化失败：%s", exc)
                self._pose = None
                self._pose_available = False

    def close(self) -> None:
        with self._lock:
            pose = self._pose
            self._pose = None
        if pose is not None:
            try:
                pose.close()
            except Exception:  # noqa: BLE001
                pass

    def _clear_pose_motion_locked(self) -> None:
        """硬切后清空姿态运动证据，避免把换镜跳变算成舞蹈动作。"""
        self._cropped.clear()
        self._last_pose = None
        self._last_pose_time = 0.0
        self._pose_legs_visible = False
        self._last_shoulder = None
        self._pose_speed = 0.0
        for queue in self._signals.values():
            queue.clear()
        self._motion_score = 0.0
        self._visual_ema = 0.0
        self._pose_body_ema = 0.0

    @staticmethod
    def _loop_feature(gray: Any) -> Any | None:
        """把画面压成 32x18 灰度块均值，作为循环重播指纹。"""
        if np is None:
            return None
        block_h = gray.shape[0] // LOOP_FEATURE_HEIGHT
        block_w = gray.shape[1] // LOOP_FEATURE_WIDTH
        if block_h <= 0 or block_w <= 0:
            return None
        cropped = gray[
            : block_h * LOOP_FEATURE_HEIGHT, : block_w * LOOP_FEATURE_WIDTH
        ]
        pooled = cropped.reshape(
            LOOP_FEATURE_HEIGHT,
            block_h,
            LOOP_FEATURE_WIDTH,
            block_w,
        ).mean(axis=(1, 3))
        return (pooled / 255.0).astype(np.float32)

    def _update_loop_locked(self, now: float) -> None:
        """查找当前画面是否与几秒到两分钟前的画面近乎逐帧重复。"""
        if np is None:
            return
        n = len(self._loop_features)
        window = max(4, int(round(LOOP_WINDOW_SECONDS * self.video_fps)))
        min_lag = max(1, int(round(LOOP_MIN_LAG_SECONDS * self.video_fps)))
        max_lag = min(
            int(round(LOOP_MAX_LAG_SECONDS * self.video_fps)), n - window
        )
        if max_lag < min_lag:
            return

        features = np.stack(list(self._loop_features))
        recent = features[-window:]
        recent_activity = (
            float(np.abs(np.diff(recent, axis=0)).mean()) if window > 1 else 0.0
        )
        matched_lag = 0
        matched_diff = 0.0
        # 最近几秒必须本身有画面变化，否则静态直播画面会在任意 lag 上“完全匹配”。
        if recent_activity >= LOOP_MIN_ACTIVITY:
            for lag in range(min_lag, max_lag + 1):
                earlier = features[-window - lag : -lag]
                frame_diffs = np.abs(recent - earlier).mean(axis=1)
                mean_diff = float(frame_diffs.mean())
                match_fraction = float(
                    (frame_diffs <= LOOP_FRAME_MATCH_DIFF).mean()
                )
                if (
                    mean_diff <= LOOP_MAX_MEAN_DIFF
                    and match_fraction >= LOOP_MATCH_FRACTION
                ):
                    matched_lag = lag
                    matched_diff = mean_diff
                    break

        if matched_lag:
            if self._loop_detected:
                self._loop_period = matched_lag / self.video_fps
                self._loop_last_seen = now
            elif abs(matched_lag - self._loop_candidate_frames) <= 2:
                self._loop_candidate_frames = matched_lag
                self._loop_candidate_count += 1
            else:
                self._loop_candidate_frames = matched_lag
                self._loop_candidate_count = 1
            if (
                not self._loop_detected
                and self._loop_candidate_count >= LOOP_CONFIRMATIONS
            ):
                self._loop_detected = True
                self._loop_period = matched_lag / self.video_fps
                self._loop_last_seen = now
                log.warning(
                    "检测到循环重播画面（周期 %.2f 秒，像素平均差 %.4f）",
                    self._loop_period,
                    matched_diff,
                )
        else:
            self._loop_candidate_frames = 0
            self._loop_candidate_count = 0
            if (
                self._loop_detected
                and now - self._loop_last_seen >= LOOP_HOLD_SECONDS
            ):
                self._loop_detected = False
                self._loop_period = 0.0
                log.info("循环重播画面已结束，恢复跳舞检测")

    # -------------------------------------------------------------- ingestion
    def ingest_audio(self, pcm: bytes, timestamp: float | None = None) -> None:
        if np is None or not pcm:
            return
        data = np.frombuffer(pcm, dtype="<i2")
        if data.size == 0:
            return
        now = time.monotonic() if timestamp is None else timestamp
        with self._lock:
            self._audio_chunks.append(data.astype(np.float32) / 32768.0)
            self._audio_samples += int(data.size)
            self._last_audio_time = now
            while self._audio_samples > self._max_audio_samples and self._audio_chunks:
                removed = self._audio_chunks.popleft()
                self._audio_samples -= int(len(removed))

    @staticmethod
    def _localized_motion(previous, current, delta, motion):
        """Separate a flat sliding overlay from multiple moving regions."""
        mask = np.abs(delta) > 0.10
        count = np.count_nonzero(mask)
        if count < max(10, mask.size * 0.012):
            return motion
        # A bright/dark flat sticker leaves the same intensity on the leading
        # and trailing edges. Check both directions and both silhouettes.
        rising = delta > 0.10
        falling = delta < -0.10
        old, new = previous[::4, ::4], current[::4, ::4]
        if min(np.count_nonzero(rising), np.count_nonzero(falling)) >= count * 0.25:
            for foreground in (np.maximum(old, new), np.minimum(old, new)):
                samples = foreground[mask]
                level = np.median(samples)
                if np.count_nonzero(np.abs(samples - level) < 6) < count * 0.94:
                    continue
                # Adjacent high-contrast outliers are a second moving part,
                # even when a much larger, plain torso dominates the mask.
                other = mask & (np.abs(foreground - level) >= 6)
                if ((other[1:] & other[:-1]).any()
                        or (other[:, 1:] & other[:, :-1]).any()):
                    continue
                if all(DanceDetector._solid_patch(img, level) for img in (old, new)):
                    # Keep weak evidence of actual pixel motion for the UI.
                    # At most 0.20 on the motion ramp, below the no-pose
                    # trigger even at high sensitivity and full audio score.
                    return min(motion, 0.009)
        # A small performer in a split layout has less screen area. Require
        # separated changes in several rows AND columns before compensating.
        if motion < 0.035 and count < mask.size * 0.12:
            across = ~mask[:, :-1] & mask[:, 1:]
            down = ~mask[:-1] & mask[1:]
            if (np.count_nonzero(across.sum(axis=1) >= 2) >= 3
                    and np.count_nonzero(down.sum(axis=0) >= 2) >= 3):
                rows, cols = np.nonzero(mask)
                half = mask.shape[1] // 2
                # Only normalize by half the image area when the activity
                # stays in one pane and extends over much of its height.
                if ((cols.max() < half or cols.min() >= half)
                        and rows.max() - rows.min() >= mask.shape[0] * 0.40):
                    return min(0.035, motion * 2.0)
        return motion

    @staticmethod
    def _solid_patch(img, level):
        y, x = np.nonzero(np.abs(img - level) < 6)
        if not y.size or y.size > img.size * 0.50:
            return False
        area = (int(x.max() - x.min()) + 1) * (int(y.max() - y.min()) + 1)
        return y.size >= 0.68 * area

    @staticmethod
    def _zoom_matches(previous, current):
        """Confirm global zoom on smoothed sparse samples, with a local veto."""
        h, w = current.shape
        # Five-pixel box filter keeps dense texture and rounding noise from
        # dominating. Work at one pixel precision for the alignment.
        def smooth(frame):
            rows = sum(frame[k:k+h-4, :] for k in range(5))
            return sum(rows[:, k:k+w-4] for k in range(5)) * 0.04

        old, new = smooth(previous), smooth(current)
        cy, cx = (h - 5) / 2, (w - 5) / 2
        y = np.arange(1, h - 5, max(1, h // 15))
        x = np.arange(1, w - 5, max(1, w // 22))
        ref = new[y[:, None], x]
        scales = np.arange(86, 115, dtype=np.float32)[:, None] / 100
        yy = np.rint((y - cy) * scales + cy).astype(int)
        xx = np.rint((x - cx) * scales + cx).astype(int)
        valid = ((yy >= 0) & (yy < h - 4))[:, :, None] & (
            (xx >= 0) & (xx < w - 4))[:, None, :]
        diff = np.abs(old[yy.clip(0, h-5)[:, :, None], xx.clip(0, w-5)[:, None, :]] - ref)
        errors = (valid * diff).sum(axis=(1, 2)) / valid.sum(axis=(1, 2))
        best = int(errors.argmin())
        if errors[best] >= 0.35 * errors[14] or errors[best] >= 5:
            return False
        # Reject alignments leaving independently moving high-contrast parts.
        return np.count_nonzero((diff[best] > 26) & valid[best]) <= 1

    @staticmethod
    def _scene_motion(previous, current, delta, raw_diff, *, tracked=False):
        """Keep local motion; discount broad lighting shifts and rigid camera pans."""
        if raw_diff <= 0.0025:
            return raw_diff
        motion = raw_diff
        if abs(float(delta.mean())) >= 0.70 * raw_diff:
            motion = float(np.abs(delta - np.median(delta)).mean())
        changed = np.count_nonzero(np.abs(delta) > 1.5 / 255) / delta.size
        # These heuristics address the motion-only fallback. A tracked
        # person can wear a solid shirt or occupy just one panel.
        if not tracked and changed < 0.40 and motion > 0.0025:
            motion = DanceDetector._localized_motion(previous, current, delta, motion)
        if changed < 0.20 or motion <= 0.0025:
            return motion

        # A lighting change confined to a panel is approximately constant along
        # one image axis. Require it to explain most of the observed difference.
        for axis in (0, 1):
            bias = np.median(delta, axis=axis, keepdims=True)
            residual = float(np.abs(delta - bias).mean())
            if residual < 0.30 * raw_diff:
                return min(motion, residual)

        # Estimate a single 2D shift from sparse anchors at full pixel resolution.
        # Confirm on a separate dense grid over the common area. Local arm or
        # torso motion should survive even if the background is also moving.
        h, w = previous.shape
        if changed < 0.60 or min(h, w) < 16:
            return motion
        radius = min(12, min(h, w) // 5)
        side = 2 * radius + 1
        windows = np.lib.stride_tricks.sliding_window_view(previous, (side, side))
        sy, sx = max(1, windows.shape[0] // 6), max(1, windows.shape[1] // 8)
        grid = windows[::sy, ::sx]
        anchors = current[radius:-radius:sy, radius:-radius:sx]
        errors = np.abs(grid - anchors[:, :, None, None]).mean(axis=(0, 1))
        row, col = np.unravel_index(errors.argmin(), errors.shape)
        dy, dx = int(row) - radius, int(col) - radius
        if not (dy or dx):
            if min(h, w) >= 48 and DanceDetector._zoom_matches(previous, current):
                return 0.0
            return motion
        y0, y1 = max(0, -dy), min(h, h - dy)
        x0, x1 = max(0, -dx), min(w, w - dx)
        old = previous[y0+dy:y1+dy:4, x0+dx:x1+dx:4]
        new = current[y0:y1:4, x0:x1:4]
        residual = float(np.abs(old - new).mean()) / 255
        if residual < 0.20 * raw_diff:
            return min(motion, residual)
        if min(h, w) >= 48 and DanceDetector._zoom_matches(previous, current):
            return 0.0
        return motion

    def ingest_frame(self, frame: Any, timestamp: float | None = None) -> None:
        """输入一帧 RGB 画面；调用 MediaPipe Pose 并更新运动量。"""
        if np is None:
            return
        timestamp = time.monotonic() if timestamp is None else timestamp
        rgb = np.asarray(frame, dtype=np.uint8)
        if rgb.ndim != 3 or rgb.shape[2] < 3 or rgb.shape[0] < 8 or rgb.shape[1] < 8:
            return
        if rgb.shape[2] > 3:
            rgb = rgb[..., :3]
        if not rgb.flags.writeable:
            rgb = rgb.copy()
        gray = np.add(rgb[..., 0], rgb[..., 1], dtype=np.float32)
        gray += rgb[..., 2]
        gray /= 3.0
        small = gray[::4, ::4]
        loop_feature = self._loop_feature(gray)
        with self._lock:
            self._frame_delta = None
            previous = self._last_frame_gray
            if previous is not None and previous.shape == gray.shape:
                delta = (small - previous[::4, ::4]) / 255.0
                raw_diff = float(np.abs(delta).mean())
                if raw_diff >= CUT_FRAME_DIFF:
                    self._clear_pose_motion_locked()
                else:
                    self._frame_delta = delta
                    tracked = bool(
                        self._last_pose and 0 <= timestamp - self._last_pose_time <= 1.8
                    )
                    motion = self._scene_motion(
                        previous, gray, delta, raw_diff, tracked=tracked
                    )
                    target = _ramp(motion, 0.0025, 0.035)
                    self._motion_score = (
                        0.70 * self._motion_score + 0.30 * target
                    )
            self._last_frame_gray = gray
            self._last_frame_time = timestamp
            if loop_feature is not None:
                self._loop_features.append(loop_feature)
            if (
                timestamp - self._last_loop_check
                >= LOOP_CHECK_INTERVAL_SECONDS
            ):
                self._last_loop_check = timestamp
                self._update_loop_locked(timestamp)
        pose = self._pose
        if pose is not None:
            landmarks: dict[int, tuple[float, float, float]] | None = None
            try:
                result = pose.process(rgb)
                pose_landmarks = getattr(result, "pose_landmarks", None)
                if pose_landmarks is not None:
                    landmarks = {}
                    for index, item in enumerate(pose_landmarks.landmark[: self.MAX_JOINTS]):
                        landmarks[index] = (
                            float(item.x),
                            float(item.y),
                            float(getattr(item, "visibility", 1.0)),
                        )
            except Exception as exc:  # noqa: BLE001 - 单帧失败不终止检测
                log.debug("姿态检测单帧失败：%s", exc)
            if landmarks:
                self.ingest_pose(landmarks, timestamp)

    def ingest_pose(
        self,
        landmarks: Mapping[int, Sequence[float]] | Sequence[Sequence[float]] | None,
        timestamp: float | None = None,
    ) -> None:
        """输入一组 33 点姿态（也可用于离线测试）。"""
        if np is None or landmarks is None:
            return
        timestamp = time.monotonic() if timestamp is None else timestamp
        source: Mapping[int, Sequence[float]]
        if isinstance(landmarks, Mapping):
            source = landmarks
        else:
            source = {
                index: value
                for index, value in enumerate(landmarks[: self.MAX_JOINTS])
                if value is not None
            }

        def joint(
            index: int, min_visibility: float | None = None
        ) -> tuple[float, float] | None:
            value = source.get(index)
            if value is None or len(value) < 2:
                return None
            visibility = float(value[2]) if len(value) > 2 else 1.0
            required = (
                self.LEG_MIN_VISIBILITY
                if min_visibility is None and index in (25, 26, 27, 28)
                else self.JOINT_MIN_VISIBILITY
                if min_visibility is None
                else min_visibility
            )
            if visibility < required:
                return None
            x, y = float(value[0]), float(value[1])
            if index in (25, 26, 27, 28) and not (-0.05 <= y <= 1.05):
                return None
            return x, y

        shoulders_l, shoulders_r = joint(11), joint(12)
        hips_l, hips_r = joint(23), joint(24)
        knees_l, knees_r = joint(25), joint(26)
        ankles_l, ankles_r = joint(27), joint(28)
        legs_visible = any(
            point is not None for point in (knees_l, knees_r, ankles_l, ankles_r)
        )
        shoulder_parts = [item for item in (shoulders_l, shoulders_r) if item is not None]
        hip_parts = [item for item in (hips_l, hips_r) if item is not None]
        if not shoulder_parts:
            return
        shoulder_mid = (
            sum(item[0] for item in shoulder_parts) / len(shoulder_parts),
            sum(item[1] for item in shoulder_parts) / len(shoulder_parts),
        )
        # 始终以肩中点为锚点：这样分屏/多路重复画面中 MediaPipe 在
        # 不同人物/面板之间跳变时，肢体相对坐标仍然连续，避免周期性
        # 信号被坐标跳变打断。全局平移（左右摇摆）不在此坐标系内，
        # 但手臂、头部、髋部和腿部的相对动作仍足以判断舞蹈。
        anchor = shoulder_mid
        torso = 0.0
        if hip_parts:
            hip_mid = (
                sum(item[0] for item in hip_parts) / len(hip_parts),
                sum(item[1] for item in hip_parts) / len(hip_parts),
            )
            torso = math.hypot(hip_mid[0] - shoulder_mid[0], hip_mid[1] - shoulder_mid[1])
        shoulder_width = 0.0
        if shoulders_l is not None and shoulders_r is not None:
            shoulder_width = math.hypot(
                shoulders_l[0] - shoulders_r[0], shoulders_l[1] - shoulders_r[1]
            )
        scale = max(shoulder_width, torso * 0.6, 0.10)
        # 连麦分屏/圆形贴纸/PK 小窗里，MediaPipe 经常在只有头肩的画面中
        # “补”出几乎没有纵向跨度、或位置仍停留在肩部附近的腿。仅靠
        # visibility 不能可靠排除这些幻影腿，还要做人体几何检查：
        # 躯干应向下延伸，至少一侧膝盖必须落在髋部下方足够远处。
        # 很多正常舞蹈构图会裁掉脚踝甚至小腿下段（脚踝不可见或 y>1），
        # 因此不强制要求脚踝可见，膝盖的躯干相对位移同样能证明身体在跳。
        visible_knees = [item for item in (knees_l, knees_r) if item is not None]
        if hip_parts and legs_visible and visible_knees:
            torso_drop = hip_mid[1] - shoulder_mid[1]
            if (
                torso_drop < self.MIN_TORSO_DROP
                or max(item[1] for item in visible_knees)
                < hip_mid[1] + self.MIN_KNEE_DROP
            ):
                legs_visible = False
        else:
            legs_visible = False

        joints: dict[int, tuple[float, float]] = {}
        for index in self.JOINT_WEIGHTS:
            point = joint(index)
            if point is None:
                continue
            joints[index] = (
                (point[0] - anchor[0]) / scale,
                (point[1] - anchor[1]) / scale,
            )

        now = float(timestamp)
        with self._lock:
            previous_shoulder = self._last_shoulder
            if previous_shoulder is not None:
                prev_x, prev_y, prev_scale = previous_shoulder[:3]
                # 镜头切换、PK 分屏成员替换或缩放特效会让关键点整体跳变。
                # 这种“跟踪目标跳变”不是人在动，必须清空短时动作证据。
                scale_ratio = scale / max(prev_scale, 1e-6)
                if (
                    math.hypot(shoulder_mid[0] - prev_x, shoulder_mid[1] - prev_y)
                    > self.POSE_ANCHOR_JUMP
                    or scale_ratio > 1.0 / self.POSE_SCALE_JUMP_RATIO
                    or scale_ratio < self.POSE_SCALE_JUMP_RATIO
                ):
                    self._clear_pose_motion_locked()
            self._last_shoulder = (shoulder_mid[0], shoulder_mid[1], scale, now)
            speed = 0.0
            previous = self._last_pose
            previous_time = self._last_pose_time
            gap = now - previous_time
            if gap > self.POSE_MAX_GAP_SECONDS:
                self._clear_pose_motion_locked()
                self._last_shoulder = (
                    shoulder_mid[0],
                    shoulder_mid[1],
                    scale,
                    now,
                )
                previous = None
            if previous and now == self._last_frame_time:
                self._cropped.observe(now, source, self._frame_delta, legs_visible)
            if previous and 0.03 <= gap <= self.POSE_MAX_GAP_SECONDS:
                weighted_speed = 0.0
                weight_sum = 0.0
                for index, weight in self.JOINT_WEIGHTS.items():
                    current = joints.get(index)
                    old = previous.get(index)
                    if current is None or old is None:
                        continue
                    distance = math.hypot(current[0] - old[0], current[1] - old[1])
                    weighted_speed += min(4.0, distance / gap) * weight
                    weight_sum += weight
                if weight_sum > 0:
                    speed = min(4.0, weighted_speed / weight_sum)
            else:
                speed = 0.0
            if gap > self.POSE_MAX_GAP_SECONDS:
                self._pose_speed *= 0.5
            self._pose_speed = 0.65 * self._pose_speed + 0.35 * speed
            self._last_pose = joints
            self._last_pose_time = now
            self._pose_legs_visible = legs_visible

            def push(name: str, value: float | None) -> None:
                if value is not None:
                    self._signals[name].append((now, float(value)))

            wrist_l = joints.get(15)
            wrist_r = joints.get(16)
            nose = joints.get(0)
            push("wrist_l_x", wrist_l[0] if wrist_l else None)
            push("wrist_l_y", wrist_l[1] if wrist_l else None)
            push("wrist_r_x", wrist_r[0] if wrist_r else None)
            push("wrist_r_y", wrist_r[1] if wrist_r else None)
            for name, index in (
                ("elbow_l", 13),
                ("elbow_r", 14),
                ("shoulder_l", 11),
                ("shoulder_r", 12),
                ("knee_l", 25),
                ("knee_r", 26),
                ("ankle_l", 27),
                ("ankle_r", 28),
            ):
                point = joints.get(index)
                if point is not None:
                    push(f"{name}_x", point[0])
                    push(f"{name}_y", point[1])
            push("shoulder_x", (shoulder_mid[0] - anchor[0]) / scale)
            push("shoulder_y", (shoulder_mid[1] - anchor[1]) / scale)
            push("head_x", nose[0] if nose else None)
            push("head_y", nose[1] if nose else None)
            if hip_parts:
                hip_mid = (
                    sum(item[0] for item in hip_parts) / len(hip_parts),
                    sum(item[1] for item in hip_parts) / len(hip_parts),
                )
                if hips_l is not None:
                    push("hip_l_x", (hips_l[0] - anchor[0]) / scale)
                    push("hip_l_y", (hips_l[1] - anchor[1]) / scale)
                if hips_r is not None:
                    push("hip_r_x", (hips_r[0] - anchor[0]) / scale)
                    push("hip_r_y", (hips_r[1] - anchor[1]) / scale)
                push("hip_x", (hip_mid[0] - anchor[0]) / scale)
                push("hip_y", (hip_mid[1] - anchor[1]) / scale)
            push("speed", speed)

    def reset_buffers(self) -> None:
        """连接重建后清空短时缓冲，防止把两段不连续的流拼在一起。"""
        with self._lock:
            self._audio_chunks.clear()
            self._audio_samples = 0
            for queue in self._signals.values():
                queue.clear()
            self._last_pose = None
            self._last_pose_time = 0.0
            self._pose_legs_visible = False
            self._last_shoulder = None
            self._last_frame_gray = None
            self._frame_delta = None
            self._cropped.clear()
            self._last_frame_time = 0.0
            self._last_audio_time = 0.0
            self._pose_speed = 0.0
            self._motion_score = 0.0
            self._score_ema = 0.0
            self._audio_ema = 0.0
            self._visual_ema = 0.0
            self._pose_body_ema = 0.0
            self._loop_features.clear()
            self._loop_detected = False
            self._loop_period = 0.0
            self._loop_last_seen = 0.0
            self._last_loop_check = -1e9
            self._loop_candidate_frames = 0
            self._loop_candidate_count = 0

    # ---------------------------------------------------------------- analysis
    def _audio_metrics_locked(self) -> tuple[float, float, float]:
        if np is None or not self._audio_chunks:
            return 0.0, 0.0, 0.0
        samples = np.concatenate(self._audio_chunks)
        if samples.size < int(self.audio_rate * 1.5):
            return 0.0, 0.0, 0.0
        take = samples[-int(self.audio_rate * 4.0) :]
        rms = float(np.sqrt(np.mean(np.square(take)) + 1e-12))
        if rms < 0.004:
            return 0.0, 0.0, rms
        gate = _smoothstep(rms, 0.008, 0.045)
        n_fft = 1024
        hop = 320
        if take.size < n_fft + hop:
            return 0.0, 0.0, rms
        max_frames = 220
        frame_count = 1 + (take.size - n_fft) // hop
        if frame_count > max_frames:
            start = take.size - ((max_frames - 1) * hop + n_fft)
            take = take[start:]
            frame_count = max_frames
        frames = np.lib.stride_tricks.sliding_window_view(take, n_fft)[::hop][:frame_count]
        window = np.hanning(n_fft)
        spectrum = np.abs(np.fft.rfft(frames * window, axis=1))
        spectrum = np.log1p(spectrum * 12.0)
        flux = np.maximum(0.0, spectrum[1:] - spectrum[:-1]).sum(axis=1)
        flux = flux - float(flux.mean())
        energy = float(np.dot(flux, flux))
        if energy <= 1e-9:
            return 0.0, 0.0, rms
        autocorr = np.correlate(flux, flux, mode="full")[len(flux) - 1 :] / energy
        fps = self.audio_rate / hop
        min_lag = max(1, int(round(fps * 60.0 / 200.0)))
        max_lag = min(len(autocorr) - 1, int(round(fps * 60.0 / 60.0)))
        if max_lag <= min_lag:
            return 0.0, 0.0, rms
        segment = autocorr[min_lag : max_lag + 1]
        best_index = int(np.argmax(segment))
        peak = float(segment[best_index])
        if peak <= 0:
            return 0.0, 0.0, rms
        score = max(0.0, min(1.0, (peak - 0.12) / 0.55)) * gate
        bpm = 60.0 * fps / float(min_lag + best_index)
        return score, bpm, rms

    def _signal_ranges_locked(
        self, names: Sequence[str], now: float
    ) -> list[float]:
        ranges: list[float] = []
        for name in names:
            queue = self._signals.get(name)
            if not queue:
                continue
            points = [(t, v) for t, v in queue if t >= now - 2.5 and t <= now + 0.2]
            if len(points) < 4:
                continue
            if points[-1][0] - points[0][0] < 1.2:
                continue
            values = [item[1] for item in points]
            ranges.append(max(values) - min(values))
        return ranges

    def _motion_amplitude_locked(
        self, now: float
    ) -> tuple[float, float, float, float]:
        """返回（总体分数，手臂幅度，躯干幅度，腿部幅度）。"""
        def maximum(values: Sequence[float | None]) -> float | None:
            present = [value for value in values if value is not None]
            return max(present) if present else None

        left_wrist = maximum(self._signal_ranges_locked(("wrist_l_x", "wrist_l_y"), now))
        right_wrist = maximum(self._signal_ranges_locked(("wrist_r_x", "wrist_r_y"), now))
        left_elbow = maximum(self._signal_ranges_locked(("elbow_l_x", "elbow_l_y"), now))
        right_elbow = maximum(self._signal_ranges_locked(("elbow_r_x", "elbow_r_y"), now))
        body = maximum(
            self._signal_ranges_locked(
                ("hip_l_x", "hip_l_y", "hip_r_x", "hip_r_y", "hip_x", "hip_y"), now
            )
        )
        leg_left = maximum(
            self._signal_ranges_locked(
                ("knee_l_x", "knee_l_y", "ankle_l_x", "ankle_l_y"), now
            )
        )
        leg_right = maximum(
            self._signal_ranges_locked(
                ("knee_r_x", "knee_r_y", "ankle_r_x", "ankle_r_y"), now
            )
        )
        head = maximum(self._signal_ranges_locked(("head_x", "head_y"), now))

        scores: list[float] = []
        for wrist, elbow in (
            (left_wrist, left_elbow),
            (right_wrist, right_elbow),
        ):
            parts: list[float] = []
            if wrist is not None:
                parts.append(_ramp(wrist, 0.30, 1.00))
            if elbow is not None:
                parts.append(_ramp(elbow, 0.20, 0.80))
            if parts:
                scores.append(max(parts))
        if body is not None:
            scores.append(_ramp(body, 0.10, 0.35) * 0.85)
        for leg in (leg_left, leg_right):
            if leg is not None:
                scores.append(_ramp(leg, 0.18, 0.65) * 0.90)
        if head is not None:
            scores.append(_ramp(head, 0.10, 0.45) * 0.25)
        if not scores:
            return 0.0, 0.0, 0.0, 0.0
        scores.sort(reverse=True)
        overall = (
            0.6 * scores[0] + 0.4 * scores[1] if len(scores) >= 2 else scores[0]
        )
        arm_amp = maximum((left_wrist, left_elbow, right_wrist, right_elbow)) or 0.0
        return overall, arm_amp, body or 0.0, maximum((leg_left, leg_right)) or 0.0

    def _periodicity_locked(
        self, now: float, bpm: float = 0.0
    ) -> tuple[float, float]:
        """返回（通用周期分数，按音乐节拍对齐的周期分数）。"""
        if np is None:
            return 0.0, 0.0
        generic_best = 0.0
        beat_best = 0.0
        window_seconds = 6.0
        for name, queue in self._signals.items():
            if name == "speed" or len(queue) < 6:
                continue
            points = list(queue)
            latest = points[-1][0]
            earliest = points[0][0]
            if latest - earliest < 1.6 or now - latest > 2.0:
                continue
            times = np.array([item[0] for item in points], dtype=np.float64)
            values = np.array([item[1] for item in points], dtype=np.float64)
            grid_end = min(now, latest)
            grid_start = max(earliest, grid_end - window_seconds)
            if grid_end - grid_start < 1.6:
                continue
            grid = np.arange(grid_start, grid_end + 1e-6, 0.25)
            if grid.size < 8:
                continue
            resampled = np.interp(grid, times, values)
            if float(np.ptp(resampled)) < self.SIGNAL_MIN_RANGE.get(name, 0.05):
                continue
            velocity = np.diff(resampled)
            velocity = velocity - float(velocity.mean())
            norm = float(np.dot(velocity, velocity))
            if norm <= 1e-9:
                continue
            autocorr = np.correlate(velocity, velocity, mode="full")[len(velocity) - 1 :] / norm
            max_lag = min(6, len(autocorr) - 1)
            if max_lag < 1:
                continue
            generic_peak = float(np.max(autocorr[1 : max_lag + 1]))
            if 40.0 <= bpm <= 220.0:
                # 姿态采样只有 4fps；检查节拍周期及其倍速（半拍跳舞）。
                beat_lag = (60.0 / bpm) / 0.25
                candidates = [
                    value for value in (beat_lag, beat_lag * 2.0) if 1.0 <= value <= max_lag
                ]
                if candidates:
                    indices = np.arange(len(autocorr), dtype=np.float64)
                    beat_peak = max(
                        float(np.interp(value, indices, autocorr, left=0.0, right=0.0))
                        for value in candidates
                    )
                else:
                    beat_peak = generic_peak
            else:
                beat_peak = generic_peak
            generic_best = max(
                generic_best, max(0.0, min(1.0, (generic_peak - 0.18) / 0.55))
            )
            beat_best = max(
                beat_best, max(0.0, min(1.0, (beat_peak - 0.18) / 0.55))
            )
        return generic_best, beat_best

    def reading(self, now: float | None = None) -> DanceReading:
        now = time.monotonic() if now is None else float(now)
        if np is None:
            return DanceReading(
                state="watching",
                reason="未安装 numpy，跳舞检测不可用",
                pose_available=False,
                updated_at=time.time(),
            )
        with self._lock:
            loop_detected = self._loop_detected
            loop_period = self._loop_period
            audio_score_raw, bpm, audio_rms = self._audio_metrics_locked()
            audio_present = audio_rms >= 0.003
            if self._last_audio_time and now - self._last_audio_time > 1.5:
                audio_score_raw, bpm, audio_present = 0.0, 0.0, False

            pose_visible = bool(
                self._last_pose_time and now - self._last_pose_time <= 1.8 and self._last_pose
            )
            pose_score = 0.0
            cropped = 0.0
            pose_speed = self._pose_speed
            pose_amplitude = 0.0
            pose_periodicity = 0.0
            pose_activity = 0.0
            arm_amp = 0.0
            body_amp = 0.0
            leg_amp = 0.0
            generic_sync = 0.0
            beat_sync = 0.0
            body_visible = bool(
                pose_visible
                and self._pose_legs_visible
                and self._last_pose
            )
            motion_score = self._motion_score
            if not self._last_frame_time or now - self._last_frame_time > 1.5:
                motion_score = 0.0
            # 没有视频帧数据时（纯姿态单元测试）不做画面运动佐证。
            motion_corroborated = (
                not self._last_frame_time
                or motion_score >= DANCE_POSE_MIN_MOTION
            )
            if pose_visible:
                pose_amplitude, arm_amp, body_amp, leg_amp = (
                    self._motion_amplitude_locked(now)
                )
                generic_sync, beat_sync = self._periodicity_locked(now, bpm)
                pose_periodicity = max(generic_sync, beat_sync)
                pose_activity = _ramp(self._pose_speed, 0.03, 0.35)
                # 幅度说明“确实在动”，周期性说明“不是一次性/无规律动作”。
                # 节拍对齐分数和通用周期分数取较高者，避免音频 BPM 估计
                # 抖动时把真正在跳的动作判成静止。
                periodicity_gate = _ramp(pose_periodicity, 0.10, 0.50)
                # 只有头肩/手臂在动的半身近景（聊天、唱歌、比手势）非常容易
                # 和舞蹈混淆。优先要求画面中能看到髋部/腿部，并且躯干或腿
                # 确实有较大动作；只有手臂动作时不启动自动录制。
                body_drive = (
                    max(
                        _ramp(body_amp, 0.04, 0.15),
                        _ramp(leg_amp, 0.10, 0.45),
                    )
                    if body_visible
                    else 0.0
                )
                pose_score = max(
                    0.0,
                    min(
                        1.0,
                        pose_amplitude
                        * periodicity_gate
                        * (0.55 + 0.45 * pose_activity)
                        * body_drive,
                    ),
                )
                if not motion_corroborated:
                    pose_score = 0.0

                # 大腿裁切需要实时节拍与真实画面运动。肩髋重复摆动是
                # 独立的周期证据，手臂短时停止不会让本分支立即归零。
                if (
                    not body_visible and not loop_detected
                    and audio_present and audio_score_raw >= 0.18 and motion_score >= 0.20
                ):
                    cropped = self._cropped.score(now) * (0.55 + 0.45 * periodicity_gate)
                    pose_score = max(pose_score, cropped)

                visual_raw = pose_score
            else:
                visual_raw = max(0.0, min(1.0, motion_score * 0.75))

            self._audio_ema = 0.50 * self._audio_ema + 0.50 * audio_score_raw
            self._visual_ema = 0.50 * self._visual_ema + 0.50 * visual_raw
            self._pose_body_ema = 0.50 * self._pose_body_ema + 0.50 * (
                pose_score if pose_visible and body_visible else 0.0
            )
            if self._audio_ema >= 0.18:
                raw = (
                    math.sqrt(max(0.0, self._audio_ema) * max(0.0, self._visual_ema))
                    if self._visual_ema > 0
                    else 0.0
                )
            elif (
                audio_present
                and pose_visible
                and body_visible
                and self._pose_body_ema >= 0.28
                and motion_score >= DANCE_POSE_ONLY_MIN_MOTION
            ):
                # 没有可用节拍时，只允许在画面确有明显变化的情况下凭
                # 全身/大半身动作触发，挡住空椅、吃饭等静态/半静态场景。
                raw = self._pose_body_ema * 0.90
            else:
                raw = 0.0
            if loop_detected:
                raw = 0.0
            self._score_ema = 0.50 * self._score_ema + 0.50 * min(1.0, raw)
            score = max(0.0, min(1.0, self._score_ema))
            audio_display = max(0.0, min(1.0, self._audio_ema))
            visual_display = max(0.0, min(1.0, self._visual_ema))
            pose_display = pose_score if pose_visible else 0.0
            motion_display = motion_score
            pose_available = bool(self._pose_available)

            if audio_display < 0.18 and visual_display < 0.18:
                reason = "尚未检测到明显节拍或动作"
            elif audio_display < 0.18:
                if not audio_present:
                    reason = "未检测到音频，不触发自动录制"
                elif (
                    self._pose_body_ema >= 0.28
                    and motion_score >= DANCE_POSE_ONLY_MIN_MOTION
                ):
                    reason = "检测到持续舞蹈动作（音乐节拍不可用）"
                else:
                    reason = "未检测到稳定的音乐节拍"
            elif cropped > 0:
                reason = "膝盖未入镜，依据髋部与躯干摆动检测"
            elif pose_visible and not body_visible and visual_display < 0.18:
                reason = "膝盖未识别，等待持续的髋部与躯干摆动"
            elif visual_display < 0.18:
                reason = (
                    "未识别到完整人体动作"
                    if (not pose_visible or not self._pose_legs_visible)
                    else "画面动作不足"
                )
            elif pose_visible:
                reason = "节拍与人体舞蹈动作同步"
            elif not pose_available:
                reason = "节拍与画面运动同步（姿态模型未启用）"
            else:
                reason = "节拍与画面运动同步（未识别到完整人体）"
            if loop_detected:
                score = 0.0
                reason = f"检测到循环重播画面（周期 {loop_period:.1f} 秒）"

            return DanceReading(
                state="watching",
                dancing=False,
                score=score,
                audio_score=audio_display,
                pose_score=pose_display,
                motion_score=motion_display,
                visual_score=visual_display,
                bpm=bpm,
                reason=reason,
                pose_visible=pose_visible,
                pose_available=pose_available,
                updated_at=time.time(),
                pose_speed=pose_speed,
                pose_amplitude=pose_amplitude,
                pose_periodicity=pose_periodicity,
                pose_activity=pose_activity,
                pose_arm_amp=arm_amp,
                pose_body_amp=body_amp,
                pose_leg_amp=leg_amp,
                pose_body_visible=bool(pose_visible and body_visible),
                cropped_torso_score=cropped,
                pose_generic_sync=generic_sync,
                pose_beat_sync=beat_sync,
                loop_detected=loop_detected,
                loop_period=loop_period,
            )


def _read_exact(stream: Any, size: int) -> bytes | None:
    """从管道读取精确的 size 字节；EOF 返回 None。"""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            if not chunks:
                return None
            return None
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def dual_output_command(source: list[str]) -> list[str]:
    """One demuxer, two binary pipes. Keep pipe 2 free of diagnostics."""
    cmd = source[:source.index("-an")]
    cmd[cmd.index("-loglevel") + 1] = "quiet"
    return cmd + ["-map", "0:v:0", *source[source.index("-an"):],
                  "-map", "0:a:0", "-vn", "-ac", "1", "-ar", str(DETECT_AUDIO_RATE),
                  "-f", "s16le", "pipe:2"]


class PreRoll:
    """Bounded, packet-aligned RAM buffer for the optional low-quality lead-in."""
    def __init__(self):
        self.lock = threading.Lock()
        self.blocks = deque()
        self.size = 0

    def push(self, data, now, seconds):
        with self.lock:
            self.blocks.append((now, data))
            self.size += len(data)
            while self.blocks and (self.size > 32 * 1024**2 or now - self.blocks[0][0] > seconds):
                self.size -= len(self.blocks.popleft()[1])

    def snapshot(self):
        with self.lock:
            return tuple(data for _, data in self.blocks)


class DanceWatcher(threading.Thread):
    """拉取最低画质检测流并输出跳舞读数。不会写任何录制文件。"""

    def __init__(
        self,
        manager: Any,
        room_id: str,
        initial_info: RoomInfo,
        on_update: Callable[[dict[str, Any]], None] | None = None,
        frame_callback: Callable[[Any, float], None] | None = None,
    ) -> None:
        super().__init__(name=f"dance-{room_id}", daemon=True)
        self.manager = manager
        self.room_id = room_id
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._info = initial_info
        self._on_update = on_update
        self._frame_callback = frame_callback
        self._reading = DanceReading(state="connecting", reason="正在等待检测流")
        self._connected = False
        self._quality = ""
        self._cdn = ""
        self._scheme = ""
        self._gate = DanceGate()
        self._detector: DanceDetector | None = None
        self._disconnected_since = 0.0
        self._loop_active = False
        self._procs: list[subprocess.Popen[bytes]] = []
        self._procs_lock = threading.Lock()
        self.buffer = PreRoll()
        self._stderr_tails: dict[int, deque[str]] = {}

    # ------------------------------------------------------------------- API
    def on_info(self, info: RoomInfo) -> None:
        with self._lock:
            self._info = info

    def stop(self, reason: str = "stopped") -> None:
        self._stop_event.set()
        self._terminate_children()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            data = self._reading.to_dict()
            data.update(
                {
                    "running": self.is_alive(),
                    "connected": self._connected,
                    "quality": self._quality,
                    "cdn": self._cdn,
                    "scheme": self._scheme,
                }
            )
            return data

    def _label(self) -> str:
        with self._lock:
            info = self._info
        name = info.streamer or self.manager.room_name(self.room_id) or "未知主播"
        return f"[{self.room_id} {name}]"

    def _info_snapshot(self) -> RoomInfo:
        with self._lock:
            return self._info

    # -------------------------------------------------------------- processes
    def _feed(self, source, decoder, seconds, buffer):
        try:
            while not self._stop_event.is_set():
                data = _read_exact(source.stdout, 188 * 64)
                if not data:
                    break
                buffer.push(data, time.monotonic(), seconds)
                view = memoryview(data)
                while view:
                    n = decoder.stdin.write(view)
                    if not n:
                        return
                    view = view[n:]
        except (ValueError, OSError):
            pass
        finally:
            try:
                decoder.stdin.close()
            except (ValueError, OSError):
                pass

    def _spawn(self, cmd: list[str], *, dual=False, pipe_input=False) -> subprocess.Popen[bytes] | None:
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            process = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE if pipe_input else subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                creationflags=creationflags,
            )
        except OSError as exc:
            log.debug("%s 启动检测流失败：%s", self._label(), exc)
            return None
        with self._procs_lock:
            self._procs.append(process)
        if dual:
            return process
        tail: deque[str] = deque(maxlen=8)
        self._stderr_tails[id(process)] = tail

        def drain() -> None:
            stream = process.stderr
            if stream is None:
                return
            try:
                while True:
                    line = stream.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", errors="replace").strip()
                    if text:
                        tail.append(safe_diagnostic(text))
            except Exception:  # noqa: BLE001
                pass

        threading.Thread(target=drain, name=f"dance-err-{self.room_id}", daemon=True).start()
        return process

    def _terminate_children(self) -> None:
        with self._procs_lock:
            procs = list(self._procs)
            self._procs.clear()
        for process in procs:
            try:
                if process.poll() is None:
                    process.terminate()
            except OSError:
                pass
        for process in procs:
            try:
                process.wait(timeout=1.5)
            except Exception:  # noqa: BLE001
                try:
                    process.kill()
                except OSError:
                    pass
            try:
                if process.stdout is not None:
                    process.stdout.close()
            except OSError:
                pass
            try:
                if process.stderr is not None:
                    process.stderr.close()
            except OSError:
                pass

    def _reader_video(
        self,
        process: subprocess.Popen[bytes],
        detector: DanceDetector,
        stats: dict[str, float],
        width: int,
        height: int,
    ) -> None:
        frame_bytes = width * height * 3
        last_sample = 0.0
        stream = process.stdout
        if stream is None:
            return
        try:
            while not self._stop_event.is_set():
                raw = _read_exact(stream, frame_bytes)
                if raw is None:
                    break
                now = time.monotonic()
                stats["last_video"] = now
                stats["video_frames"] += 1
                if np is None:
                    continue
                frame = np.frombuffer(raw, dtype=np.uint8).reshape(height, width, 3)
                if self._frame_callback is not None and now - last_sample >= 1.0:
                    last_sample = now
                    try:
                        self._frame_callback(frame.copy(), now)
                    except Exception:  # noqa: BLE001
                        pass
                detector.ingest_frame(frame, now)
        except Exception as exc:  # noqa: BLE001
            log.debug("%s 视频检测读取失败：%s", self._label(), exc)
        finally:
            stats["video_done"] = 1.0

    def _reader_audio(
        self,
        process: subprocess.Popen[bytes],
        detector: DanceDetector,
        stats: dict[str, float],
    ) -> None:
        stream = process.stderr
        if stream is None:
            return
        chunk_size = int(DETECT_AUDIO_RATE * 0.2) * 2
        try:
            while not self._stop_event.is_set():
                raw = _read_exact(stream, chunk_size)
                if raw is None:
                    break
                now = time.monotonic()
                stats["last_audio"] = now
                stats["audio_bytes"] += len(raw)
                detector.ingest_audio(raw)
        except Exception as exc:  # noqa: BLE001
            log.debug("%s 音频检测读取失败：%s", self._label(), exc)
        finally:
            stats["audio_done"] = 1.0

    # ----------------------------------------------------------------- publish
    def _publish(
        self,
        reading: DanceReading,
        connected: bool,
        quality: str = "",
        cdn: str = "",
        scheme: str = "",
    ) -> None:
        reading.connected = connected
        reading.updated_at = time.time()
        with self._lock:
            self._reading = reading
            self._connected = connected
            if quality:
                self._quality = quality
            if cdn:
                self._cdn = cdn
            if scheme:
                self._scheme = scheme
        callback = self._on_update
        if callback is not None:
            try:
                callback(reading.to_dict())
            except Exception:  # noqa: BLE001
                log.debug("%s 跳舞检测回调失败", self._label(), exc_info=True)

    def _make_gate_reading(
        self,
        detector: DanceDetector,
        now: float,
        connected: bool,
        state_override: str = "",
        gate: DanceGate | None = None,
    ) -> DanceReading:
        gate = gate or self._gate
        reading = detector.reading(now)
        settings = self.manager.get_settings()
        room = self.manager.get_room(self.room_id)
        if room:
            settings = room.detection_settings(settings)
        if connected:
            self._disconnected_since = 0.0
            gate.configure(
                getattr(settings, "dance_sensitivity", "normal"),
                getattr(settings, "dance_start_seconds", DEFAULT_DANCE_START_SECONDS),
                getattr(settings, "dance_stop_seconds", DEFAULT_DANCE_STOP_SECONDS),
            )
            if reading.loop_detected:
                # 循环重播不是真正的直播跳舞，立即撤销自动录制许可。
                gate.reset(now)
                reading.dancing = False
                reading.progress = 0.0
            else:
                gate.update(reading.score, now)
            reading.state = gate.state
            reading.dancing = gate.dancing
            reading.progress = gate.progress
            if gate.dancing and gate.below_since is not None:
                reading.tail_remaining = max(0., gate.stop_seconds - (now - gate.below_since))
            self._note_loop_state(reading.loop_detected, reading.loop_period)
        else:
            if self._disconnected_since <= 0.0:
                gate.interrupt()
                self._disconnected_since = now
            grace = max(
                DANCE_DISCONNECT_GRACE_MIN,
                min(
                    float(
                        getattr(
                            settings,
                            "dance_stop_seconds",
                            DEFAULT_DANCE_STOP_SECONDS,
                        )
                    ),
                    DANCE_DISCONNECT_GRACE_MAX,
                ),
            )
            if not gate.dancing:
                # 断流时正在累计的“开始确认”不再可信，直接作废，避免重连后
                # 用断流前的时间戳立刻判定为跳舞。
                gate.reset(now)
            elif now - self._disconnected_since >= grace:
                gate.reset(now)
                if not self._stop_event.is_set():
                    log.warning(
                        "%s 跳舞检测流中断超过 %.0f 秒，无法确认动作，停止自动录制",
                        self._label(),
                        grace,
                    )
            reading.state = state_override or (
                "reconnecting" if gate.dancing else "connecting"
            )
            reading.dancing = gate.dancing
            reading.progress = 0.0
            reading.score = 0.0
            reading.reason = (
                "正在连接检测流…"
                if not gate.dancing
                else "检测流重连中，继续等待跳舞"
            )
        reading.gate_opening = gate.opening if reading.dancing else None
        return reading

    def _note_loop_state(self, detected: bool, period: float) -> None:
        if detected and not self._loop_active:
            log.warning(
                "%s 检测到循环重播画面（周期 %.1f 秒），已跳过自动录制",
                self._label(),
                period,
            )
        elif not detected and self._loop_active:
            log.info("%s 循环重播画面已结束，恢复跳舞检测", self._label())
        self._loop_active = bool(detected)

    # ---------------------------------------------------------------- main run
    def run(self) -> None:
        if np is None:
            self._publish(
                DanceReading(
                    state="stopped",
                    reason="未安装 numpy，跳舞检测不可用",
                    pose_available=False,
                ),
                False,
            )
            return
        detector = DanceDetector()
        self._detector = detector
        failures = 0
        try:
            while not self._stop_event.is_set():
                info = self._info_snapshot()
                if info is None or not info.recordable:
                    self._publish(
                        self._make_gate_reading(
                            detector, time.monotonic(), False, state_override="watching"
                        ),
                        False,
                    )
                    self._stop_event.wait(0.5)
                    continue
                settings = self.manager.get_settings()
                room_cfg = self.manager.get_room(self.room_id) or RoomConfig(room_id=self.room_id)
                if time.time() - info.fetched_at > 60:
                    try:
                        fresh = self.manager.client().fetch_room(self.room_id)
                    except Exception as exc:  # noqa: BLE001
                        log.debug("%s 刷新检测流信息失败：%s", self._label(), exc)
                    else:
                        if fresh.recordable:
                            self.on_info(fresh)
                            info = fresh
                        else:
                            self._publish(
                                self._make_gate_reading(
                                    detector, time.monotonic(), False, state_override="watching"
                                ),
                                False,
                            )
                            self._stop_event.wait(1.0)
                            continue
                quality = pick_dance_quality(info)
                if quality is None:
                    log.debug("%s 没有可用于跳舞检测的画质", self._label())
                    self._stop_event.wait(1.0)
                    continue
                prefer_cdn = room_cfg.cdn or "auto"
                candidates = build_candidates(info, quality, prefer_cdn)
                ffmpeg_path = self.manager.ffmpeg_path()
                if not candidates or ffmpeg_path is None:
                    log.debug("%s 缺少可用的检测线路或 FFmpeg", self._label())
                    self._stop_event.wait(1.0)
                    continue

                candidate: StreamCandidate = candidates[failures % len(candidates)]
                cmd_video = build_detection_command(
                    ffmpeg_path,
                    candidate.url,
                    "video",
                    normalize_proxy(settings.proxy),
                    headers=candidate.line.headers or None,
                )
                self._stderr_tails.clear()
                self.buffer = PreRoll()
                seconds = room_cfg.detection_settings(settings).pre_roll_seconds
                cmd = dual_output_command(cmd_video)
                source = None
                if seconds and failures < 2:
                    # Pass through low bitrate packets once, with a bounded ring before decoding.
                    source = self._spawn(cmd_video[:cmd_video.index("-an")] + [
                        "-map", "0:v:0", "-map", "0:a:0", "-c", "copy", "-f", "mpegts", "pipe:1"])
                    if source:
                        cmd = [str(ffmpeg_path), "-loglevel", "quiet", "-nostdin", "-f", "mpegts",
                               "-probesize", "256k", "-analyzeduration", "1000000", "-i", "pipe:0",
                               *cmd[cmd.index("-map"):]]
                video_proc = self._spawn(cmd, dual=True, pipe_input=source is not None)
                if video_proc and source:
                    threading.Thread(target=self._feed, args=(source, video_proc, seconds, self.buffer),
                                     daemon=True, name=f"preroll-{self.room_id}").start()
                if video_proc is None:
                    self._terminate_children()
                    failures += 1
                    if failures in (1, 5, 10):
                        log.warning("%s 启动跳舞检测流失败，稍后重试", self._label())
                    delay = min(10.0, max(1.0, settings.reconnect_delay) * (2 ** min(failures - 1, 2)))
                    self._stop_event.wait(delay)
                    continue

                self._publish(
                    self._make_gate_reading(
                        detector,
                        time.monotonic(),
                        False,
                        state_override="reconnecting" if self._gate.dancing else "connecting",
                    ),
                    False,
                    quality.name,
                    candidate.line.cdn,
                    candidate.scheme,
                )
                stats: dict[str, float] = {
                    "video_frames": 0.0,
                    "audio_bytes": 0.0,
                    "last_video": 0.0,
                    "last_audio": 0.0,
                    "video_done": 0.0,
                    "audio_done": 0.0,
                }
                video_reader = threading.Thread(
                    target=self._reader_video,
                    args=(
                        video_proc,
                        detector,
                        stats,
                        DETECT_VIDEO_WIDTH,
                        DETECT_VIDEO_HEIGHT,
                    ),
                    name=f"dance-video-{self.room_id}",
                    daemon=True,
                )
                audio_reader = threading.Thread(
                    target=self._reader_audio,
                    args=(video_proc, detector, stats),
                    name=f"dance-audio-{self.room_id}",
                    daemon=True,
                )
                video_reader.start()
                audio_reader.start()
                cycle_started = time.monotonic()
                last_eval = 0.0
                connected = False
                while not self._stop_event.is_set():
                    if (video_proc.poll() is not None or stats["video_done"] or stats["audio_done"]
                            or (source and source.poll() is not None)):
                        break
                    updated_room = self.manager.get_room(self.room_id)
                    if updated_room and updated_room.detection_settings(self.manager.get_settings()).pre_roll_seconds != seconds:
                        break
                    now = time.monotonic()
                    if not connected and (
                        stats["video_frames"] > 0 and stats["audio_bytes"] > 0
                    ):
                        connected = True
                    if not connected and now - cycle_started > max(8.0, settings.stall_timeout):
                        break
                    if connected and now - min(stats["last_video"], stats["last_audio"]) > max(
                        5.0, settings.stall_timeout
                    ):
                        break
                    if now - last_eval >= 0.25:
                        last_eval = now
                        reading = self._make_gate_reading(
                            detector, now, connected, gate=self._gate
                        )
                        self._publish(
                            reading,
                            connected,
                            quality.name,
                            candidate.line.cdn,
                            candidate.scheme,
                        )
                    self._stop_event.wait(0.05)

                self._terminate_children()
                video_reader.join(timeout=1.0)
                audio_reader.join(timeout=1.0)
                had_data = stats["video_frames"] > 0 or stats["audio_bytes"] > 0
                detached = self._make_gate_reading(
                    detector,
                    time.monotonic(),
                    False,
                    state_override="stopped" if self._stop_event.is_set() else "reconnecting",
                )
                detached.score = 0.0
                self._publish(
                    detached,
                    False,
                    quality.name,
                    candidate.line.cdn,
                    candidate.scheme,
                )
                if self._stop_event.is_set():
                    break
                detector.reset_buffers()
                self._gate.interrupt()
                failures = 0 if had_data else failures + 1
                if not had_data and failures in (1, 3, 8):
                    tail = ""
                    with self._procs_lock:
                        tails = list(self._stderr_tails.values())
                    if tails and tails[-1]:
                        tail = tails[-1][-1]
                    log.warning(
                        "%s 跳舞检测流未获取到数据（线路 %s/%s）%s",
                        self._label(),
                        candidate.line.cdn,
                        candidate.scheme,
                        f"：{tail}" if tail else "",
                    )
                delay = (
                    DETECT_RECONNECT_INTERVAL
                    if had_data
                    else min(
                        15.0,
                        max(1.0, settings.reconnect_delay) * (2 ** min(failures - 1, 2)),
                    )
                )
                self._stop_event.wait(delay)
        except Exception as exc:  # noqa: BLE001
            log.exception("%s 跳舞检测线程异常：%s", self._label(), exc)
            self._publish(
                DanceReading(
                    state="stopped",
                    reason=f"跳舞检测异常：{exc}",
                    updated_at=time.time(),
                ),
                False,
            )
        finally:
            self._terminate_children()
            detector.close()
            if self._stop_event.is_set():
                reading = self._make_gate_reading(
                    detector, time.monotonic(), False, state_override="stopped"
                )
                reading.dancing = False
                reading.score = 0.0
                reading.reason = "跳舞检测已停止"
                self._publish(reading, False)
