"""Shared local media tools. Never pass a user file as a writable output."""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import stat as file_stat
import subprocess
import time
from pathlib import Path

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    _create_file = _kernel.CreateFileW
    _create_file.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE)
    _create_file.restype = wintypes.HANDLE
    _close_handle = _kernel.CloseHandle
    _close_handle.argtypes = (wintypes.HANDLE,)
    _close_handle.restype = wintypes.BOOL


def writer_active(path: Path) -> bool:
    """Detect an open Windows writer, including FFmpeg in another process.

    Request FILE_READ_DATA (zero access skips sharing checks). Allow readers
    and deletion, but omit FILE_SHARE_WRITE. Close immediately, before any
    decoder runs. No media reads, sidecar files or stale process IDs.
    """
    if os.name != "nt":
        return False
    # OPEN_EXISTING, OPEN_NO_RECALL | OPEN_REPARSE_POINT. Never follow a replaced leaf.
    handle = _create_file(str(path), 1, 1 | 4, None, 3, 0x00100000 | 0x00200000, None)
    if handle == wintypes.HANDLE(-1).value:
        error = ctypes.get_last_error()
        if error in (32, 33):  # sharing or lock violation
            return True
        raise ctypes.WinError(error)
    _close_handle(handle)
    return False


def require_idle(path: Path) -> None:
    if writer_active(path):
        raise ValueError("视频正在写入或被独占，请等待录制结束后重试。")


def source_revision(path: Path, stamp: int, size: int) -> str:
    """Selected files only. Never hash an entire recording or store native file IDs."""
    message = "原片已变化或无法确认，请检查文件后重新选择。"
    try:
        st = path.stat()
        if (not file_stat.S_ISREG(st.st_mode) or not st.st_ino or
                (st.st_mtime_ns, st.st_size) != (stamp, size)):
            raise ValueError(message)
        require_idle(path)
        with path.open("rb", buffering=0) as stream:
            if size <= 65536:
                # A small source moved away and restored can still be verified exactly.
                data = stream.read(65537)
                if len(data) != size:
                    raise ValueError(message)
                revision = hashlib.sha256(data).hexdigest()
            elif os.name == "nt":
                # Windows st_ctime is creation time. FileBasicInfo also exposes
                # ChangeTime, which advances on writes even if mtime is restored.
                basic = (ctypes.c_longlong * 5)()
                handle = wintypes.HANDLE(msvcrt.get_osfhandle(stream.fileno()))
                if not _kernel.GetFileInformationByHandleEx(handle, 0, ctypes.byref(basic), ctypes.sizeof(basic)):
                    raise ValueError(message)
                if basic[3] <= 0:
                    raise ValueError(message)
                revision = basic[3]
            else:
                revision = st.st_ctime_ns
        after = path.stat()
        if not os.path.samestat(st, after) or (after.st_mtime_ns, after.st_size) != (stamp, size):
            raise ValueError(message)
        fields = (st.st_dev, st.st_ino, stamp, size, revision)
        return "v1:" + hashlib.sha256(repr(fields).encode("ascii")).hexdigest()
    except OSError as exc:
        raise ValueError(message) from exc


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


def _run_probe(cmd, cancel, timeout=40, *, discard_errors=False):
    """Drain both pipes while keeping slow probes cancellable on Windows."""
    stderr = subprocess.DEVNULL if discard_errors else subprocess.PIPE
    if cancel is None:
        return subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr,
                              timeout=timeout, creationflags=HIDDEN)
    if cancel.is_set():
        raise InterruptedError("已取消，原片保留")
    deadline = time.monotonic() + timeout
    with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=stderr, creationflags=HIDDEN) as proc:
        try:
            while not cancel.is_set():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd, timeout)
                try:
                    out, err = proc.communicate(timeout=min(.1, remaining))
                except subprocess.TimeoutExpired:
                    continue
                if not cancel.is_set():
                    return subprocess.CompletedProcess(cmd, proc.returncode, out, err)
            raise InterruptedError("已取消，原片保留")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()


def probe(ffmpeg: Path, path: Path, *, detailed: bool = False, cancel=None) -> dict:
    """Return duration, streams and a conservative stream-copy compatibility key."""
    require_idle(path)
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
    res = _run_probe(cmd, cancel)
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
