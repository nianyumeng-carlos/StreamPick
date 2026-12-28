"""录制会话：调用 FFmpeg 持续录制 FLV，支持分段、标题变化切割、重连与故障转移。"""

from __future__ import annotations

import logging
import os
import stat
import subprocess
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import danmaku
from .config import GlobalSettings, RoomConfig, normalize_proxy
from .ffmpeg_utils import http_header_args
from .huya import DEFAULT_UA, HUYA_HOME, StreamCandidate, build_candidates, pick_quality
from .media import _run_probe, check_space, probe, safe_diagnostic
from .naming import reserve_path
from .models import RoomInfo, SegmentResult
from .naming import format_duration, human_size, make_room_directory, make_segment_path, unique_path

if TYPE_CHECKING:  # pragma: no cover
    from .manager import RecorderManager

log = logging.getLogger("stream_pick")

STOP_REASON_LABELS = {
    "manual": "手动停止",
    "live_ended": "直播已结束",
    "replay": "已切换为轮播",
    "schedule_end": "已到自动录制结束时间",
    "auto_disabled": "已关闭自动录制",
    "room_removed": "直播间已删除",
    "app_exit": "退出程序",
    "dance_stopped": "检测到跳舞结束",
    "stopped": "录制已停止",
}

OUTPUT_FORMATS = {"flv": "flv", "ts": "mpegts", "mkv": "matroska"}


@dataclass
class SegmentOutcome:
    outcome: str = "start_failed"
    runtime: float = 0.0
    size: int = 0
    started: bool = False
    returncode: int | None = None
    stderr_tail: list[str] = field(default_factory=list)
    unverified: bool = False
    probe_unknown: bool = False

    @property
    def has_media(self) -> bool:
        return self.size > 0 and not self.unverified


# Bound only local decode checks, never live recording or exports.
_FRAME_SLOTS = threading.BoundedSemaphore(2)
# FFmpeg decode error threshold and AVERROR_INVALIDDATA (Windows returns a DWORD).
_DECODE_ERRORS = {69, (-int.from_bytes(b"INDA", "little")) & 0xffffffff}


def _has_decoded_frame(ffmpeg: Path | str, path: Path, cancel=None) -> bool | None:
    """True 有帧，False 无帧或解码失败，None 工具或时间不足，留待重扫。"""
    fmt = OUTPUT_FORMATS.get(path.suffix.lower().lstrip("."))
    if not fmt:
        return None
    deadline = time.monotonic() + 3
    if not _FRAME_SLOTS.acquire(blocking=False):
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or (cancel is not None and cancel.is_set()):
                return None
            if _FRAME_SLOTS.acquire(timeout=min(.1, remaining)):
                break
    try:
        args = [str(ffmpeg), "-nostdin", "-v", "error", "-filter_threads", "1",
                "-protocol_whitelist", "file", "-f", fmt, "-threads", "1", "-i", str(path),
                "-map", "0:v:0?", "-map", "0:a:0?", "-frames:v", "1", "-frames:a", "1",
                "-threads", "1"]
        # Both attempts share the queue and execution budget. A null muxer alone
        # can succeed on empty input, so require abort_on empty_output.
        for output in (["-f", "framecrc", "pipe:1"], ["-abort_on", "empty_output", "-f", "null", "-"]):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            result = _run_probe(args + output, cancel, timeout=remaining, discard_errors=True)
            if output[-1] == "pipe:1":
                if any(line.partition(b",")[0].strip().isdigit() for line in result.stdout.splitlines()):
                    return True
                if result.returncode == 0:
                    return False
            elif result.returncode == 0:
                return True
            if (result.returncode & 0xffffffff) in _DECODE_ERRORS:
                return False
        return None
    except (OSError, subprocess.TimeoutExpired):
        return None
    finally:
        _FRAME_SLOTS.release()


def _close_pipe(pipe: Any) -> None:
    if pipe is not None:
        try:
            pipe.close()
        except (OSError, ValueError):
            pass


def _remove_empty_reservation(path: Path) -> None:
    """Keep changed or unreadable outputs, even when FFmpeg failed to start."""
    try:
        entry = path.lstat()
        if stat.S_ISREG(entry.st_mode) and not entry.st_size:
            path.unlink()
    except OSError:
        pass


def build_ffmpeg_command(
    ffmpeg_path: Path | str,
    url: str,
    output_path: Path,
    file_format: str = "flv",
    read_timeout_seconds: int = 30,
    proxy: str = "",
    headers: dict[str, str] | None = None,
) -> list[str]:
    muxer = OUTPUT_FORMATS.get(file_format, "flv")
    cmd = [
        str(ffmpeg_path),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "warning",
        "-stats_period", "0.25", "-progress", "pipe:2",
        "-y",  # Only for an exclusively reserved empty output.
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
            "-map",
            "0:v?",
            "-map",
            "0:a?",
            "-c",
            "copy",
            "-sn",
            "-dn",
            "-f",
            muxer,
            str(output_path),
        ]
    )
    return cmd


MERGEABLE_SEGMENT_REASONS = ("end", "stalled")


def group_reconnect_segments(segments: list[SegmentResult], max_seconds=0, max_bytes=0) -> list[list[SegmentResult]]:
    """把同一会话中因断流连续产生的分段编为一组，供无损合并。

    一个分段如果不是因为断流结束（例如到达时长/大小上限、标题变化、
    手动停止），它就是这一组的终点；下一段属于新的文件，不再合并。
    """
    groups: list[list[SegmentResult]] = []
    current: list[SegmentResult] = []
    elapsed = size = 0
    for segment in segments:
        duration = segment.duration or max(0., segment.ended_at - segment.started_at)
        if current and (
            (max_seconds and elapsed + duration > max_seconds + 1)
            or (max_bytes and size + segment.size > max_bytes + 1048576)
            or Path(segment.path).suffix.lower() != Path(current[-1].path).suffix.lower()
            or Path(segment.path).parent != Path(current[-1].path).parent
            or segment.title != current[-1].title
            or segment.quality != current[-1].quality
        ):
            # 标题或画质变化意味着换了一个新的直播版本，不能拼到旧文件里。
            groups.append(current)
            current = []
        if not current:
            elapsed = size = 0
        current.append(segment)
        elapsed += duration
        size += segment.size
        if segment.reason not in MERGEABLE_SEGMENT_REASONS:
            groups.append(current)
            current = []
    if current:
        groups.append(current)
    return groups


def build_concat_command(
    ffmpeg_path: Path | str,
    list_path: Path,
    output_path: Path,
    muxer: str = "flv",
) -> list[str]:
    """构建把多个同编码分段无损拼成一个文件的 FFmpeg 命令。"""
    return [
        str(ffmpeg_path),
        "-hide_banner",
        "-nostats",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(list_path),
        "-map",
        "0:v?",
        "-map",
        "0:a?",
        "-c",
        "copy",
        "-sn",
        "-dn",
        "-f",
        muxer,
        str(output_path),
    ]


def _same_segment(before: os.stat_result, after: os.stat_result) -> bool:
    """FFmpeg reads can update atime. Preserve identity and modification checks."""
    return (os.path.samestat(before, after)
            and before.st_size == after.st_size
            and before.st_mtime_ns == after.st_mtime_ns
            and before.st_ctime_ns == after.st_ctime_ns
            and before.st_mode == after.st_mode
            and before.st_nlink == after.st_nlink
            and before.st_uid == after.st_uid
            and before.st_gid == after.st_gid)


class RecorderSession(threading.Thread):
    """单个直播间的连续录制会话。由 RoomWorker 启动，同一房间同一时间最多一个。"""

    def __init__(self, manager: "RecorderManager", room_id: str, initial_info: RoomInfo) -> None:
        super().__init__(name=f"record-{room_id}", daemon=True)
        self.manager = manager
        self.room_id = room_id
        self._lock = threading.RLock()
        self._stop_event = threading.Event()
        self._stop_reason_code = ""
        self._info = initial_info
        self.start_reason = None
        self._session_started_at = time.time()
        self._announced = False
        self._cover_started = False
        # 单个媒体分段的实时状态（供界面显示）
        self._current_path: Path | None = None
        self._current_part = 0
        self._current_segment_title = initial_info.title or "未命名直播"
        self._current_quality = ""
        self._current_cdn = ""
        self._current_scheme = ""
        self._current_started_at = 0.0
        self._current_size = 0
        self._session_segments = 0
        self._session_bytes = 0
        self._completed_segments: list[SegmentResult] = []
        self._segment_started_epoch = 0.0
        self._last_quality_warning = ""
        self._last_info_error_log = 0.0
        self._exit_reason = ""
        self._phase = "connecting"
        self._reading = None
        self._samples = []
        self._pins = []
        self._media_seconds = 0.
        self._chat = None
        self.chat_enabled = False
        self._prior_seconds = self._prior_bytes = 0
        self.disk_blocked = False
        self.lead_in = ()

    # ------------------------------------------------------------------ API
    def active_paths(self):
        with self._lock:
            paths = [Path(s.path) for s in self._completed_segments]
            if self._current_path:
                paths.append(self._current_path)
        return {p.resolve() for p in paths}

    def pin(self) -> float:
        """Use FFmpeg output time, never the live stream or wall clock."""
        with self._lock:
            if self._phase != "recording" or not self._current_path or self._media_seconds <= 0:
                raise ValueError("请等待录制开始或断流重连完成")
            t = round(self._media_seconds, 3)
            if not self._pins or t - self._pins[-1][0] >= .25:
                self._pins.append((t, ""))
            return self._pins[-1][0]

    def on_dance(self, reading):
        with self._lock:
            self._reading = (time.monotonic(), reading)

    def _progress(self, seconds):
        with self._lock:
            self._media_seconds = max(self._media_seconds, seconds)
            if not self._reading or (self._samples and seconds - self._samples[-1][0] < .19):
                return
            when, reading = self._reading
            fresh = reading.get("connected") and time.monotonic() - when < 2
            score = round(100 * reading.get("score", 0)) if fresh else -1
            self._samples.append((round(seconds, 3), score, int(bool(reading.get("loop_detected")))))

    def _index(self, segment, removed=()):
        try:
            self.manager.library.record(Path(segment.path), self.room_id, self._info.streamer,
                                        segment.duration, segment.samples, segment.sensitivity, removed,
                                        pins=segment.pins, started=segment.started_at,
                                        start_reason=self.start_reason)
        except Exception:
            log.exception("%s 历史索引写入失败，视频仍保留", self._label())

    def on_info(self, info: RoomInfo) -> None:
        """由 RoomWorker 推送新的可录制信息（仅 live/replay 且有线路时调用）。"""
        with self._lock:
            if not info.recordable:
                return
            if not info.title and self._info.title:
                info.title = self._info.title
            if not info.streamer and self._info.streamer:
                info.streamer = self._info.streamer
            self._info = info

    def request_stop(self, reason: str = "stopped") -> None:
        with self._lock:
            if not self._stop_reason_code:
                self._stop_reason_code = reason or "stopped"
        self._stop_event.set()

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            path = self._current_path
            size = self._current_size
            if path is not None:
                try:
                    size = path.stat().st_size
                except OSError:
                    pass
            now = time.time()
            return {
                "active": self.is_alive() and not self._stop_event.is_set(),
                "recording": self._phase == "recording",
                "phase": self._phase,
                "pin_count": len(self._pins),
                "chat_status": self._chat.state if self._chat else "",
                "chat_count": self._chat.count if self._chat else 0,
                "session_started_at": self._session_started_at,
                "duration": max(0.0, now - self._session_started_at),
                "segment_duration": max(0.0, now - self._current_started_at) if self._current_started_at else 0.0,
                "size": size,
                "session_segments": self._session_segments,
                "session_bytes": self._session_bytes,
                "path": str(path) if path else "",
                "part": self._current_part,
                "segment_title": self._current_segment_title,
                "quality": self._current_quality,
                "cdn": self._current_cdn,
                "scheme": self._current_scheme,
            }

    # ------------------------------------------------------------- helpers
    def _info_snapshot(self) -> RoomInfo:
        with self._lock:
            return self._info

    def _label(self) -> str:
        info = self._info_snapshot()
        name = info.streamer or self.manager.room_name(self.room_id) or "未知主播"
        return f"[{self.room_id} {name}]"

    def _should_refresh_info(self, info: RoomInfo, settings: GlobalSettings) -> bool:
        max_age = max(60, settings.poll_interval * 3)
        return (time.time() - info.fetched_at) > max_age or not info.lines

    def _fetch_info(self) -> RoomInfo | None:
        try:
            return self.manager.client().fetch_room(self.room_id)
        except Exception as exc:  # noqa: BLE001 - 网络错误要重试
            now = time.time()
            if now - self._last_info_error_log >= 30:
                self._last_info_error_log = now
                log.warning("%s 刷新直播信息失败：%s", self._label(), exc)
            return None

    def _current_room_config(self) -> RoomConfig:
        return self.manager.get_room(self.room_id) or RoomConfig(room_id=self.room_id)

    def _mark_current(self, **kwargs: Any) -> None:
        with self._lock:
            for key, value in kwargs.items():
                setattr(self, key, value)

    def _announce_started(self, info: RoomInfo, quality_label: str, candidate: StreamCandidate, path: Path) -> None:
        with self._lock:
            if self._announced:
                return
            self._announced = True
        name = info.streamer or self.manager.room_name(self.room_id) or "未知主播"
        quality_text = quality_label or "服务器默认"
        log.info(
            "%s 开始录制：%s（画质 %s，线路 %s/%s）→ %s",
            self._label(),
            info.title or "未命名直播",
            quality_text,
            candidate.line.cdn,
            candidate.scheme,
            path,
        )
        self.manager.emit(
            "recording_started",
            room_id=self.room_id,
            name=name,
            title=info.title,
            path=str(path),
            quality=quality_text,
            cdn=candidate.line.cdn,
        )

    def _start_cover_download(self, info: RoomInfo, room_dir: Path, session_start_epoch: float) -> None:
        with self._lock:
            if self._cover_started or not info.cover_url:
                return
            self._cover_started = True
        cover_url = info.cover_url
        stamp = datetime.fromtimestamp(session_start_epoch).strftime("%Y%m%d-%H%M%S")
        path = unique_path(room_dir / f"封面-{stamp}.jpg")
        label = self._label()

        def worker() -> None:
            try:
                data = self.manager.client().fetch_bytes(cover_url)
                if not data or not (
                    data.startswith(b"\xff\xd8\xff")
                    or data.startswith(b"\x89PNG\r\n\x1a\n")
                    or (data.startswith(b"RIFF") and data[8:12] == b"WEBP")
                ):
                    log.debug("%s 封面内容不是有效图片，已跳过", label)
                    return
                path.write_bytes(data)
                log.debug("%s 已保存封面：%s", label, path)
            except Exception as exc:  # noqa: BLE001 - 封面失败不影响录制
                log.debug("%s 封面下载失败：%s", label, exc)

        threading.Thread(target=worker, name=f"cover-{self.room_id}", daemon=True).start()

    def _wait_or_stop(self, seconds: float, wake: threading.Event | None = None) -> bool:
        """等待指定秒数；收到停止请求立即返回 True。"""
        deadline = time.monotonic() + max(0.0, seconds)
        while not self._stop_event.is_set():
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            self._stop_event.wait(min(remaining, 0.25))
        return True

    # ------------------------------------------------------------- main run
    def run(self) -> None:
        try:
            self._capture()
        except Exception:
            log.exception("%s 录制异常，保留已有分段", self._label())
            self._exit_reason = "录制异常"
        finally:
            self._finalize()

    def _capture(self) -> None:
        failures = 0
        while not self._stop_event.is_set():
            info = self._info_snapshot()
            room_cfg = self._current_room_config()
            settings = self.manager.get_settings()
            if not info.recordable:
                self._exit_reason = STOP_REASON_LABELS["live_ended"]
                break
            if self._should_refresh_info(info, settings):
                fresh = self._fetch_info()
                if fresh is not None:
                    if not fresh.recordable:
                        self._exit_reason = (
                            STOP_REASON_LABELS["replay"]
                            if fresh.status == "replay"
                            else STOP_REASON_LABELS["live_ended"]
                        )
                        break
                    self.on_info(fresh)
                    info = fresh

            quality, warning = pick_quality(
                info,
                room_cfg.quality if room_cfg.quality and room_cfg.quality != "auto" else settings.default_quality,
            )
            if warning and warning != self._last_quality_warning:
                self._last_quality_warning = warning
                log.warning("%s %s", self._label(), warning)
            prefer_cdn = room_cfg.cdn if room_cfg.cdn and room_cfg.cdn != "auto" else settings.prefer_cdn
            candidates = build_candidates(info, quality, prefer_cdn)
            if not candidates:
                log.error("%s 没有可用的直播流线路（可能直播流信息已变化），稍后重试", self._label())
                failures += 1
                if self._wait_or_stop(min(settings.reconnect_delay * 2, 30)):
                    break
                continue

            candidate = candidates[failures % len(candidates)]
            ffmpeg_path = self.manager.ffmpeg_path()
            if ffmpeg_path is None:
                log.error("%s 未找到 FFmpeg，无法录制。请在设置中指定 ffmpeg.exe 路径。", self._label())
                self._exit_reason = "FFmpeg 不可用"
                break
            settings = self.manager.get_settings()
            record_root = self.manager.record_root()
            room_dir = make_room_directory(
                record_root,
                room_id=self.room_id,
                streamer=info.streamer or self.manager.room_name(self.room_id),
                template=settings.folder_template,
            )
            try:
                room_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                log.error("%s 无法创建录制目录 %s：%s", self._label(), room_dir, exc)
                self._exit_reason = "无法创建录制目录"
                break
            start_dt = datetime.now()
            part = self._session_segments + 1
            segment_title = info.title or "未命名直播"
            path = make_segment_path(
                room_dir,
                room_id=self.room_id,
                streamer=info.streamer or self.manager.room_name(self.room_id),
                title=segment_title,
                start=start_dt,
                part=part,
                ext=settings.file_format,
                template=settings.filename_template,
            )
            try:
                check_space(room_dir, settings.min_free_mb)
                path = reserve_path(path)
            except OSError as exc:
                self.disk_blocked = True
                self._exit_reason = str(exc)
                log.error("%s 无法写入，30 秒后重试：%s", self._label(), exc)
                self.manager.emit("disk_blocked", reason=str(exc), room_id=self.room_id)
                break
            quality_name = quality.name if quality else "服务器默认"
            prior = self._completed_segments[-1] if self._completed_segments else None
            if not prior or (prior.title, prior.quality, Path(prior.path).parent, Path(prior.path).suffix) != (
                    segment_title, quality_name, path.parent, path.suffix):
                self._prior_seconds = self._prior_bytes = 0
            self._mark_current(_media_seconds=0., _samples=[], _pins=[])
            self.chat_enabled = room_cfg.record_danmaku
            track = danmaku.ChatTrack(path, info, normalize_proxy(settings.proxy), lambda: self._media_seconds,
                                      pool=getattr(self.manager, "web_chat", None))
            self._mark_current(_chat=track)
            try:
                outcome = self._record_media(candidate, path, info, quality, start_dt, part, segment_title, settings)
                try:
                    file_stamp = path.stat() if outcome.size else None
                except OSError:
                    file_stamp = None
            finally:
                chat_stamp = track.close()
                self._mark_current(_chat=None)
            self._mark_current(_phase="reconnecting")
            if outcome.started and outcome.has_media:
                self._start_cover_download(info, room_dir, start_dt.timestamp())

            warn_due = failures == 0 or (failures + 1) % 10 == 0
            if outcome.unverified:
                try:
                    self.manager.library.mark_pending(path, "unknown" if outcome.probe_unknown else "frames")
                except Exception:
                    if warn_due:
                        log.warning("%s 无法写入待复核状态，原文件已保留，扫描时可能重新收录", self._label())
            if outcome.unverified and warn_due:
                reason = ("本地校验未完成，可在每日回顾重新扫描" if outcome.probe_unknown
                          else "未确认可解码的媒体帧")
                log.warning("%s %s，原文件已保留，未计入录制（线路 %s）",
                            self._label(), reason, candidate.line.cdn)
            if outcome.has_media:
                finished = SegmentResult(
                    path=str(path),
                    room_id=self.room_id,
                    part=part,
                    title=segment_title,
                    started_at=start_dt.timestamp(),
                    ended_at=time.time(),
                    size=outcome.size,
                    quality=(quality.name if quality else "服务器默认"),
                    cdn=candidate.line.cdn,
                    scheme=candidate.scheme,
                    reason=outcome.outcome,
                    duration=self._media_seconds or outcome.runtime,
                    samples=self._samples,
                    pins=self._pins,
                    chat_stamp=chat_stamp,
                    file_stamp=file_stamp,
                    sensitivity=room_cfg.detection_settings(settings).dance_sensitivity,
                )
                self._prior_seconds += finished.duration
                self._prior_bytes += finished.size
                if finished.reason in MERGEABLE_SEGMENT_REASONS:
                    if settings.segment_minutes and self._prior_seconds >= settings.segment_minutes * 60:
                        finished.reason = "duration_limit"
                    elif settings.segment_size_mb and self._prior_bytes >= settings.segment_size_mb * 1048576:
                        finished.reason = "size_limit"
                if finished.reason not in MERGEABLE_SEGMENT_REASONS:
                    self._prior_seconds = self._prior_bytes = 0
                self._index(finished)
                with self._lock:
                    self._session_segments += 1
                    self._session_bytes += outcome.size
                    self._completed_segments.append(finished)
                    self._current_path = None
                    self._current_size = 0
                    self._current_part = 0
                self.manager.record_segment(finished)
                if outcome.outcome == "title_changed":
                    log.info(
                        "%s 直播标题变化，已自动分段：第 %s 段已保存（%s）",
                        self._label(),
                        part,
                        human_size(outcome.size),
                    )
                elif outcome.outcome in ("duration_limit", "size_limit"):
                    limit_text = "达到时长上限" if outcome.outcome == "duration_limit" else "达到大小上限"
                    log.info(
                        "%s %s，第 %s 段已保存（%s，%s）",
                        self._label(),
                        limit_text,
                        part,
                        human_size(outcome.size),
                        format_duration(outcome.runtime),
                    )
            else:
                with self._lock:
                    self._current_path = None
                    self._current_size = 0
                    self._current_part = 0

            if self.disk_blocked:
                break
            if outcome.outcome == "fatal":
                self._exit_reason = "FFmpeg 不可用"
                break
            if outcome.outcome == "stop":
                self._exit_reason = STOP_REASON_LABELS.get(
                    self._stop_reason_code or "stopped", "录制已停止"
                )
                break
            # A local probe failure is not evidence of a bad CDN. Keep intentional
            # splits and sustained live progress separate from empty/failed starts.
            if (not outcome.unverified or outcome.probe_unknown) and outcome.outcome in (
                    "duration_limit", "size_limit", "title_changed"):
                failures = 0
                if self._stop_event.is_set():
                    break
                continue

            # 已经录到数据后连接正常结束（部分 CDN 会定期断开 FLV 连接）
            # 视为正常断流，快速重连且不轮换线路；只有无数据的失败才退避。
            normal_drop = outcome.outcome == "end" and outcome.has_media
            if outcome.probe_unknown and outcome.started and outcome.outcome == "end":
                failures = 0
            elif normal_drop:
                if outcome.runtime >= 30:
                    log.warning("%s 直播流中断，已保存已录内容，准备重连", self._label())
                else:
                    log.debug("%s 直播流已结束，已保存已录内容，准备重连", self._label())
                failures = 0
            else:
                # 失败重连：轮换线路，刷新信息，退避等待
                if outcome.outcome == "start_failed":
                    if failures == 0:
                        log.error(
                            "%s 启动 FFmpeg 失败（线路 %s/%s）%s",
                            self._label(),
                            candidate.line.cdn,
                            candidate.scheme,
                            f"：{outcome.stderr_tail[-1]}" if outcome.stderr_tail else "",
                        )
                elif not outcome.unverified and outcome.outcome == "stalled":
                    if outcome.has_media or warn_due:
                        log.warning(
                            "%s 直播流超过 %s 秒没有新数据，准备重连（线路 %s）",
                            self._label(),
                            int(settings.stall_timeout),
                            candidate.line.cdn,
                        )
                elif not outcome.unverified and outcome.outcome == "end" and warn_due:
                    # 有数据的正常断流已由 normal_drop 处理。
                    tail = outcome.stderr_tail[-1] if outcome.stderr_tail else "FFmpeg 提前退出"
                    log.warning(
                        "%s 录制失败，未写入数据（线路 %s/%s）：%s",
                        self._label(),
                        candidate.line.cdn,
                        candidate.scheme,
                        tail,
                    )
                # 默认无数据超时也是 30 秒。仅凭耗时清零会反复命中首条坏线路。
                if outcome.has_media and outcome.runtime >= 30:
                    failures = 0
                else:
                    failures += 1
            if self._stop_event.is_set():
                break

            fresh = self._fetch_info()
            if fresh is not None:
                if not fresh.recordable:
                    self._exit_reason = (
                        STOP_REASON_LABELS["replay"]
                        if fresh.status == "replay"
                        else STOP_REASON_LABELS["live_ended"]
                    )
                    break
                self.on_info(fresh)

            backoff = min(settings.reconnect_delay * (2 ** min(failures, 3)), 60)
            if self._wait_or_stop(backoff):
                break

    # ------------------------------------------------------ one media segment
    def _record_media(
        self,
        candidate: StreamCandidate,
        path: Path,
        info: RoomInfo,
        quality: Any,
        start_dt: datetime,
        part: int,
        segment_title: str,
        settings: GlobalSettings,
    ) -> SegmentOutcome:
        ffmpeg_path = self.manager.ffmpeg_path()
        if ffmpeg_path is None:
            _remove_empty_reservation(path)
            return SegmentOutcome(outcome="fatal")
        cmd = build_ffmpeg_command(
            ffmpeg_path,
            candidate.url,
            path,
            settings.file_format,
            read_timeout_seconds=settings.stall_timeout,
            proxy=normalize_proxy(settings.proxy),
            headers=candidate.line.headers or None,
        )
        stderr_lines: deque[str] = deque(maxlen=30)

        def drain_stderr() -> None:
            try:
                assert proc.stderr is not None
                for raw_line in proc.stderr:
                    line = raw_line.decode("utf-8", errors="replace").strip()
                    if line.startswith("out_time_us="):
                        try:
                            self._progress(max(0., int(line.split("=")[1])/1e6))
                        except ValueError:
                            pass
                    elif line and not line.partition("=")[0].replace("_", "").isalnum():
                        stderr_lines.append(safe_diagnostic(line))
            except Exception:  # noqa: BLE001
                pass
            finally:
                # Only the reader closes its pipe. Closing from another thread can
                # block behind a pending read if Windows refused to stop FFmpeg.
                _close_pipe(proc.stderr)

        reader = None
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.PIPE,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
            )
        except OSError as exc:
            _remove_empty_reservation(path)
            return SegmentOutcome(
                outcome="start_failed",
                stderr_tail=[str(exc)],
                started=False,
            )

        try:
            stderr_thread = threading.Thread(
                target=drain_stderr, name=f"ffmpeg-stderr-{self.room_id}", daemon=True
            )
            stderr_thread.start()
            reader = stderr_thread

            quality_label = quality.label if quality is not None else "服务器默认"
            start_mono = time.monotonic()
            self._mark_current(
                _current_path=path,
                _current_part=part,
                _current_segment_title=segment_title,
                _current_quality=quality_label,
                _current_cdn=candidate.line.cdn,
                _current_scheme=candidate.scheme,
                _current_started_at=start_dt.timestamp(),
                _current_size=0,
                _segment_started_epoch=start_dt.timestamp(),
            )
            started = False
            next_check = start_mono

            def announce():
                self._mark_current(_phase="recording")
                self._announce_started(info, quality_label, candidate, path)
                self.manager.emit("segment_started", room_id=self.room_id, part=part, path=str(path),
                                  title=segment_title, quality=quality_label, cdn=candidate.line.cdn)
                if self.lead_in:
                    try:
                        lead_path = reserve_path(path.with_name(f"{path.stem}-预录.ts"))
                        with lead_path.open("wb") as handle:
                            handle.writelines(self.lead_in)
                    except OSError as exc:
                        log.warning("%s 无法保存预录：%s", self._label(), exc)
                    self.lead_in = ()

            outcome = "end"
            runtime = 0.0
            size = 0
            last_size = -1
            last_growth = start_mono
            while True:
                now = time.monotonic()
                runtime = now - start_mono
                try:
                    size = path.stat().st_size
                except OSError:
                    size = 0
                if not started and size > 0 and self._media_seconds > 0 and proc.poll() is None:
                    announce()
                    started = True
                if started and self._chat:
                    self._chat.enable(self.chat_enabled)
                if now >= next_check:
                    next_check = now + 2
                    try:
                        check_space(path.parent, settings.min_free_mb)
                    except OSError as exc:
                        self.disk_blocked = True
                        self._exit_reason = str(exc)
                        log.error("%s %s", self._label(), exc)
                        self.manager.emit("disk_blocked", reason=str(exc), room_id=self.room_id)
                        outcome = "disk_full"
                        break
                if size != last_size:
                    if size > last_size:
                        last_growth = now
                    last_size = size
                    with self._lock:
                        self._current_size = size

                if self._stop_event.is_set():
                    outcome = "stop"
                    break
                if proc.poll() is not None:
                    outcome = "end"
                    break

                latest_info = self._info_snapshot()
                latest_title = (latest_info.title or "").strip()
                if settings.split_on_title_change and latest_title and latest_title != segment_title:
                    outcome = "title_changed"
                    break
                if settings.segment_minutes > 0 and self._prior_seconds + (self._media_seconds or runtime) >= settings.segment_minutes * 60:
                    outcome = "duration_limit"
                    break
                if settings.segment_size_mb > 0 and self._prior_bytes + size >= settings.segment_size_mb * 1024 * 1024:
                    outcome = "size_limit"
                    break
                if now - last_growth >= settings.stall_timeout:
                    outcome = "stalled"
                    break
                self._stop_event.wait(0.25)
        finally:
            self._stop_process(proc, reader)

        try:
            size = path.stat().st_size
            empty, unreadable = size == 0, False
        except FileNotFoundError:
            size = 0
            empty, unreadable = False, False
        except OSError:
            # 无法读取属性不等于文件为空，不能据此删除原件。
            size = 0
            empty, unreadable = False, True
        returncode = proc.poll()
        runtime = time.monotonic() - start_mono
        tail = list(stderr_lines)[-5:]

        # An already requested stop still needs to verify its final segment.
        # A stop arriving while validation runs should interrupt it promptly.
        cancel = None if outcome == "stop" else self._stop_event
        decoded = _has_decoded_frame(ffmpeg_path, path, cancel) if size > 0 else False
        unverified = unreadable or (size > 0 and not decoded)
        if not started and size > 0 and not unverified:
            announce()
            started = True
        if empty:
            # 没有数据的失败尝试不保留空文件
            _remove_empty_reservation(path)
        if size > 0 and outcome in ("end", "stalled") and returncode not in (0, None):
            log.debug("%s FFmpeg 返回码 %s：%s", self._label(), returncode, " | ".join(tail[-2:]))
        return SegmentOutcome(
            outcome=outcome,
            runtime=runtime,
            size=size,
            started=started,
            returncode=returncode,
            stderr_tail=tail,
            unverified=unverified,
            probe_unknown=unreadable or decoded is None,
        )

    def _stop_process(self, proc: subprocess.Popen, reader: threading.Thread | None = None) -> None:
        try:
            try:
                if proc.poll() is not None:
                    return
            except OSError:
                pass
            try:
                if proc.stdin is not None:
                    proc.stdin.write(b"q\n")
                    proc.stdin.flush()
            except (OSError, ValueError):
                pass
            for timeout, escalate in ((6.0, proc.terminate), (3.0, proc.kill)):
                try:
                    proc.wait(timeout=timeout)
                    return
                except (subprocess.TimeoutExpired, OSError):
                    try:
                        escalate()
                    except OSError:
                        pass
            # Never validate, merge or remove a segment if exit is unconfirmed.
            try:
                proc.wait(timeout=2.0)
            except (subprocess.TimeoutExpired, OSError):
                # TimeoutExpired includes the entire FFmpeg command, including signed URLs.
                raise RuntimeError("FFmpeg 退出状态无法确认，已保留原文件") from None
        finally:
            _close_pipe(proc.stdin)
            if reader is None:
                _close_pipe(proc.stderr)
            else:
                reader.join(timeout=2.0)

    # -------------------------------------------------- reconnect segment merge
    def _merge_reconnect_segments(self) -> None:
        """在一次连续录制会话结束时，把断流重连产生的碎片合并回去。"""
        if len(self._completed_segments) < 2:
            return
        ffmpeg_path = self.manager.ffmpeg_path()
        if ffmpeg_path is None:
            return
        settings = self.manager.get_settings()
        for group in group_reconnect_segments(self._completed_segments, settings.segment_minutes * 60,
                                              settings.segment_size_mb * 1048576):
            if len(group) >= 2:
                self._merge_segment_group(group, ffmpeg_path)

    def _merge_segment_group(
        self,
        group: list[SegmentResult],
        ffmpeg_path: Path,
    ) -> None:
        paths = [Path(segment.path) for segment in group]
        if len({p.resolve() for p in paths}) != len(paths):
            log.warning("%s 分段路径重复，跳过合并", self._label())
            return
        if any(not path.is_file() or path.stat().st_size != s.size for path, s in zip(paths, group)):
            log.warning("%s 部分断流分段不存在或为空，保留原分段", self._label())
            return
        first = paths[0]
        suffix = first.suffix.lower().lstrip(".")
        muxer = OUTPUT_FORMATS.get(suffix)
        if muxer is None:
            log.warning("%s 不支持的自动合并格式：.%s，保留原分段", self._label(), suffix)
            return
        old_total = sum(int(segment.size) for segment in group)
        token = uuid.uuid4().hex
        list_path = first.parent / f".merge-{token}.txt"
        temp_path = first.parent / f".merge-{token}{first.suffix}"
        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0
        try:
            settings = self.manager.get_settings()
            check_space(first.parent, settings.min_free_mb, old_total)
            stamps = [p.stat() for p in paths]
            # The path could have been reused while later fragments were recording.
            if any(part.file_stamp is None or not _same_segment(part.file_stamp, stamp)
                   for part, stamp in zip(group, stamps)):
                log.warning("%s 分段已变化，跳过合并", self._label())
                return
            if len({(s.st_dev, s.st_ino) for s in stamps}) != len(paths):
                return
            inputs = [probe(ffmpeg_path, p, detailed=True) for p in paths]
            if any(item["streams"] != inputs[0]["streams"] for item in inputs):
                log.warning("%s 媒体参数不同，保留原分段", self._label())
                return
            with list_path.open("x", encoding="utf-8") as handle:
                for path in paths:
                    escaped = path.resolve().as_posix().replace("'", "'\\''")
                    handle.write(f"file '{escaped}'\n")
            cmd = build_concat_command(ffmpeg_path, list_path, temp_path, muxer)
            proc = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                creationflags=creationflags,
                timeout=600,
            )
            if (
                proc.returncode != 0
                or not temp_path.is_file()
                or temp_path.stat().st_size <= 0
            ):
                tail = proc.stderr.decode("utf-8", errors="replace").strip()[-300:]
                log.warning(
                    "%s 断流分段自动合并失败，保留原分段%s",
                    self._label(),
                    f"：{tail}" if tail else "",
                )
                return
            merged_size = temp_path.stat().st_size
            if merged_size < int(old_total * 0.9):
                log.warning(
                    "%s 断流分段自动合并结果明显偏小，保留原分段",
                    self._label(),
                )
                return
            output = probe(ffmpeg_path, temp_path, detailed=True)
            expected = sum(i["duration"] for i in inputs)
            if (output["streams"] != inputs[0]["streams"]
                    or abs(output["duration"] - expected) > max(.75, expected * .005)
                    or any(not _same_segment(stamp, p.stat()) for p, stamp in zip(paths, stamps))):
                log.warning("%s 分段发生变化或合并校验失败，保留原片", self._label())
                return
            os.replace(temp_path, first)
        except Exception as exc:  # noqa: BLE001 - 合并失败不能影响已录制文件
            log.warning("%s 断流分段自动合并失败，保留原分段：%s", self._label(), exc)
            return
        finally:
            for leftover in (list_path, temp_path):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass

        removed_files = 0
        removed_bytes = 0
        removed = []
        for path, segment, stamp in zip(paths[1:], group[1:], stamps[1:]):
            try:
                if not _same_segment(stamp, path.stat()) or path.samefile(first):
                    continue
                path.unlink()
                removed.append(path)
            except OSError as exc:
                log.warning("%s 无法删除已合并分段 %s：%s", self._label(), path.name, exc)
                continue
            removed_files += 1
            removed_bytes += int(segment.size)
        # 第一段被合并结果覆盖；其余成功删除的分段从文件数和字节数中扣掉。
        offset, samples, pins = 0., [], []
        for part, media in zip(group, inputs):
            samples.extend((round(offset + t, 3), score, loop)
                           for t, score, loop in part.samples if t < media["duration"])
            pins.extend((round(offset + min(t, media["duration"]), 3), name) for t, name in part.pins)
            offset += media["duration"]
        group[0].duration = output["duration"]
        group[0].samples = samples
        group[0].pins = pins
        self._index(group[0], removed)
        danmaku.merge(group, inputs)
        size_delta = merged_size - int(group[0].size) - removed_bytes
        with self._lock:
            self._session_segments = max(0, self._session_segments - removed_files)
            self._session_bytes = max(0, self._session_bytes + size_delta)
        self.manager.record_merge(
            room_id=self.room_id,
            merged_path=str(first),
            removed_files=removed_files,
            size_delta=size_delta,
        )
        log.info(
            "%s 已把 %s 个断流分段合并为一个视频：%s（%s）",
            self._label(),
            len(group),
            first,
            human_size(merged_size),
        )
        if removed_files < len(group) - 1:
            log.warning(
                "%s 自动合并后有 %s 个旧分段未能删除，请检查磁盘权限",
                self._label(),
                len(group) - 1 - removed_files,
            )

    def _finalize(self) -> None:
        self._mark_current(_phase="merging")
        try:
            self._merge_reconnect_segments()
        except Exception:
            log.exception("%s 合并异常，请检查原片", self._label())
        if not self._exit_reason:
            if self._stop_reason_code:
                self._exit_reason = STOP_REASON_LABELS.get(self._stop_reason_code, "录制已停止")
            else:
                self._exit_reason = "录制已结束"
        with self._lock:
            announced = self._announced
            segments = self._session_segments
            total_bytes = self._session_bytes
            self._current_path = None
            self._current_size = 0
        if announced or segments > 0:
            log.info(
                "%s 录制结束（%s），共 %s 个分段，%s，用时 %s",
                self._label(),
                self._exit_reason,
                segments,
                human_size(total_bytes),
                format_duration(time.time() - self._session_started_at),
            )
        self.manager.emit(
            "recording_stopped",
            room_id=self.room_id,
            name=self._info_snapshot().streamer or self.manager.room_name(self.room_id),
            reason=self._exit_reason,
            segments=segments,
            total_bytes=total_bytes,
        )
