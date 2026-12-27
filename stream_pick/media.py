"""Shared local media tools. Never pass a user file as a writable output."""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def safe_diagnostic(line: str) -> str:
    """Suppress entire network diagnostics before truncation or logging."""
    if re.search(r"://|[?&]\w+=|cookie|authorization|bearer|token|wssecret|signature", line, re.I):
        return "FFmpeg: [network details hidden]"
    return line[:400]


def available(path: Path) -> int:
    while not path.exists() and path.parent != path:
        path = path.parent
    return shutil.disk_usage(path).free


def check_space(path: Path, reserve_mb: int, extra: int = 0) -> None:
    if (reserve_mb or extra) and available(path) < reserve_mb * 1048576 + extra:
        raise OSError(f"磁盘空间不足，需预留 {reserve_mb} MB，请检查 {path}")


def probe(ffmpeg: Path, path: Path, *, detailed: bool = False) -> dict:
    """Return duration, streams and a conservative stream-copy compatibility key."""
    sibling = Path(ffmpeg).with_name("ffprobe.exe" if os.name == "nt" else "ffprobe")
    exe = str(sibling) if sibling.is_file() else shutil.which("ffprobe")
    if not exe:
        raise RuntimeError("需要 ffprobe，请将它和 ffmpeg 放在同一目录。")
    fields = "format=duration:stream=codec_type,codec_name,width,height,sample_rate,channels,pix_fmt"
    cmd = [exe, "-v", "error"]
    if detailed:
        fields += (",index,profile,level,time_base,r_frame_rate,channel_layout,"
                   "sample_aspect_ratio,extradata_hash:stream_side_data=rotation")
        cmd += ["-show_data_hash", "sha256"]
    cmd += ["-show_entries", fields, "-of", "json", str(path.resolve())]
    res = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                         timeout=40, creationflags=HIDDEN)
    if res.returncode:
        raise RuntimeError(f"无法读取视频 {path.name}，请检查文件和 ffprobe。")
    data = json.loads(res.stdout)
    try:
        seconds = float(data["format"]["duration"])
    except (KeyError, ValueError, TypeError):
        seconds = 0
    streams = [s for s in data.get("streams", []) if s.get("codec_type") in ("video", "audio")]
    if not math.isfinite(seconds) or seconds <= 0 or not streams:
        raise ValueError(f"无法确认 {path.name} 的媒体时长")
    return dict(duration=seconds, streams=streams,
                audio=any(s["codec_type"] == "audio" for s in streams),
                video=any(s["codec_type"] == "video" for s in streams))


def clock_text(seconds: float) -> str:
    minutes, tenth = divmod(round(max(0, seconds) * 10), 600)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02d}:{minutes:02d}:{tenth / 10:04.1f}"


def parse_clock(value: str) -> float:
    if not re.fullmatch(r"(?:\d+:){0,2}\d+(?:\.\d+)?", value.strip()):
        raise ValueError("请填写秒数或 时:分:秒，如 01:23.5")
    fields = value.strip().split(":")
    result = 0.
    for i, field in enumerate(fields):
        number = float(field)
        if i and number >= 60:
            raise ValueError("分、秒须小于 60")
        result = result * 60 + number
    if not math.isfinite(result):
        raise ValueError("时间无效")
    return result
