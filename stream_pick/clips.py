"""Dance highlights on a *media* clock, independent of live recording hysteresis."""
from __future__ import annotations

import os
import subprocess
import tempfile
import threading
from contextlib import ExitStack, contextmanager
from pathlib import Path

from . import danmaku
from .dance import (DANCE_THRESHOLDS, DETECT_AUDIO_RATE, DETECT_VIDEO_FPS,
                    DETECT_VIDEO_HEIGHT, DETECT_VIDEO_WIDTH, DanceDetector, np)
from .library import EXPORT_FOLDER
from .media import HIDDEN, check_space, probe
from .naming import sanitize_component

Range = tuple[float, float]


def normalize_ranges(ranges, duration: float) -> list[Range]:
    """Coalesce overlaps so exported footage is never duplicated."""
    result = []
    for start, end in sorted(ranges):
        if not 0 <= start < end <= duration + .051 or start >= duration:
            raise ValueError("请检查起止时间，片段必须在视频时长范围内")
        end = min(duration, end)
        if result and start < result[-1][1]:
            start, previous_end = result.pop()
            end = max(previous_end, end)
        result.append((start, end))
    return result


def highlights(samples, duration, sensitivity="normal", gap=8, minimum=4, before=3, after=4):
    """Samples are (seconds, score in percent, loop flag). -1 means no signal.

    Require evidence above the start threshold. Weaker motion can sustain
    a passage but gaps don't count towards minimum active time.
    """
    high, low = DANCE_THRESHOLDS.get(sensitivity, DANCE_THRESHOLDS["normal"])
    groups = []
    split = True
    for idx, (t, score, loop) in enumerate(samples):
        if loop:
            split = True
            continue
        if score < low * 100 or t >= duration:
            continue
        following = samples[idx + 1][0] if idx + 1 < len(samples) else t + .25
        end = min(duration, t + 1, following)
        if end <= t:
            continue
        if split or not groups or t - groups[-1][1] > gap:
            groups.append([t, end, 0., 0.])
            split = False
        group = groups[-1]
        group[1] = end
        group[2] += end - t
        if score >= high * 100:
            group[3] += end - t
    return normalize_ranges(
        [(max(0, start - before), min(duration, end + after))
         for start, end, active, strong in groups
         if active >= minimum and strong >= min(1., minimum / 2)], duration)


def check_cancelled(cancel):
    if cancel.is_set():
        raise InterruptedError("已取消，原片未修改")


@contextmanager
def _reader(cmd, cancel):
    proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, creationflags=HIDDEN)
    finished = threading.Event()

    def watch():
        while not finished.wait(.2):
            if cancel.is_set():
                if proc.poll() is None:
                    proc.kill()
                break

    threading.Thread(target=watch, daemon=True).start()
    try:
        yield proc
    finally:
        finished.set()
        if proc.poll() is None:
            proc.kill()
        proc.wait()
        proc.stdout.close()


def analyze(ffmpeg, path, media, cancel, report, detector_factory=DanceDetector):
    """Decode existing files locally. No network, training or saved frames."""
    if np is None or not media["video"]:
        raise ValueError("需要视频轨和 numpy")
    fps, w, h = int(DETECT_VIDEO_FPS), DETECT_VIDEO_WIDTH, DETECT_VIDEO_HEIGHT
    base = [str(ffmpeg), "-v", "error", "-nostdin", "-threads", "2", "-i", str(path)]
    samples = []
    with ExitStack() as stack:
        detector = detector_factory()
        stack.callback(detector.close)
        if not detector.reading().pose_available:
            raise RuntimeError(getattr(detector, "pose_error", None) or
                               "姿态检测不可用，请检查 MediaPipe 或手动标记片段。")
        video = stack.enter_context(_reader(base + [
            "-map", "0:v:0", "-vf", f"fps={fps},scale={w}:{h}:flags=area",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"], cancel))
        audio = None
        if media["audio"]:
            audio = stack.enter_context(_reader(base + [
                "-map", "0:a:0", "-ac", "1", "-ar", str(DETECT_AUDIO_RATE),
                "-af", "aresample=async=1:first_pts=0", "-f", "s16le", "pipe:1"], cancel))
        while True:
            check_cancelled(cancel)
            frame = video.stdout.read(w * h * 3)
            if len(frame) != w * h * 3:
                break
            t = len(samples) / fps
            if audio:
                detector.ingest_audio(audio.stdout.read(2 * DETECT_AUDIO_RATE // fps), t + 1)
            detector.ingest_frame(np.frombuffer(frame, dtype=np.uint8).reshape(h, w, 3), t + 1)
            reading = detector.reading(t + 1)
            samples.append((t, round(reading.score * 100), int(reading.loop_detected)))
            if len(samples) % fps == 0:
                report(min(.99, t / media["duration"]), "正在分析舞蹈动作")
        check_cancelled(cancel)
        if video.wait(timeout=10) or not samples:
            raise ValueError("解码失败，请检查源视频")
    return samples


def seek_input(t):
    # Seeking to zero can skip the first GOP of FLVs with a positive start PTS.
    return ["-ss", str(t)] if t > 0 else []


def preview(ffmpeg, path, t, *, small=False):
    scale = "128:72" if small else "960:540"
    cmd = [str(ffmpeg), "-v", "error", "-nostdin", *seek_input(t), "-i", str(path),
           "-frames:v", "1", "-vf", f"scale={scale}:force_original_aspect_ratio=decrease",
           "-f", "image2pipe", "-c:v", "png", "pipe:1"]
    return subprocess.run(cmd, capture_output=True, timeout=15, creationflags=HIDDEN).stdout


def run_export(cmd, cancel, target, reserve, update, *, cwd=None):
    check_cancelled(cancel)
    check_space(target.parent, reserve)
    with tempfile.TemporaryFile() as err:
        with subprocess.Popen(
            cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
            creationflags=HIDDEN, cwd=cwd
        ) as proc:
            def drain():
                for line in proc.stdout:
                    if line.startswith(b"out_time_us="):
                        try:
                            update(float(line.split(b"=")[1]) / 1e6)
                        except ValueError:
                            pass
            reader = threading.Thread(target=drain, daemon=True)
            reader.start()
            try:
                while proc.poll() is None:
                    cancel.wait(.25)
                    check_cancelled(cancel)
                    check_space(target.parent, reserve)
            finally:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
                reader.join()
        if proc.returncode or not target.is_file():
            err.seek(max(0, err.tell() - 500))
            raise RuntimeError("导出失败 " + err.read().decode("utf-8", "replace").strip())


def publish_export(temp, folder, stem, suffix):
    for i in range(1, 10001):
        path = folder / (stem + ("" if i == 1 else f"_{i}") + suffix)
        try:
            if os.name == "nt":
                os.rename(temp, path)  # Windows refuses to overwrite an existing file.
            else:
                os.link(temp, path)
            return path
        except FileExistsError:
            continue
    raise FileExistsError("导出目录同名文件过多")


def export(ffmpeg, path, ranges, cancel, report, *, precise=True, combine=False,
           reserve=1024, folder=None, burn=False):
    """Validate staged outputs before publishing. Never edit the input."""
    path = Path(path).resolve()
    media = probe(ffmpeg, path, cancel=cancel)
    ranges = normalize_ranges(ranges, media["duration"])
    if not media["video"] or not ranges:
        raise ValueError("请选择有效的视频片段")
    folder = (folder or path.parent / EXPORT_FOLDER).resolve()
    folder.mkdir(exist_ok=True, parents=True)
    stem = sanitize_component(path.stem, max_len=80)
    precise = precise or combine or burn
    if burn:
        stem += "-带弹幕"
    ext = ".mp4" if precise else ".mkv"
    base = [str(ffmpeg), "-nostdin", "-v", "error", "-n", "-progress", "pipe:1"]
    duration = sum(end - start for start, end in ranges)
    total = duration * (1.1 if combine else 1)
    done = 0.
    with tempfile.TemporaryDirectory(dir=folder, prefix=".clips-") as tmp:
        files = []
        if burn:
            danmaku.stage(path, tmp, danmaku.track_stamp(path))
        for i, (start, end) in enumerate(ranges, 1):
            target = Path(tmp) / f"{i:04d}{ext}"
            cmd = base + seek_input(start) + ["-i", str(path), "-t", str(end - start),
                          "-map", "0:v:0", "-map", "0:a:0?"]
            if precise:
                vf = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
                if burn:
                    vf += "," + danmaku.overlay(start)
                cmd += ["-vf", vf, "-c:v", "libx264",
                        "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p",
                        "-threads", "4", "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"]
            else:
                cmd += ["-c", "copy", "-avoid_negative_ts", "make_zero"]
            run_export(cmd + [str(target)], cancel, target, reserve,
                 lambda t: report(min(.99, (done + min(t, end-start))/total), f"正在导出 {i}/{len(ranges)}"), cwd=tmp if burn else None)
            output = probe(ffmpeg, target, cancel=cancel)
            if (not output["video"] or media["audio"] != output["audio"] or
                    (precise and abs(output["duration"] - (end-start)) > max(.5, (end-start)*.01))):
                raise ValueError("切片音视频轨或时长校验失败，请检查源文件")
            whole = burn and not start and end == media["duration"]
            files.append((target, stem if whole else f"{stem}-舞段{i:02d}-{int(start)}s"))
            done += end - start
        if combine and len(files) > 1:
            check_cancelled(cancel)
            # The joined file coexists with every staged clip until validation.
            check_space(folder, reserve, sum(f.stat().st_size for f, _ in files))
            listing = Path(tmp) / "list.txt"
            listing.write_text("".join(f"file '{f.name}'\n" for f, _ in files), encoding="utf8")
            target = Path(tmp) / "all.mp4"
            run_export(base + ["-f", "concat", "-i", str(listing), "-c", "copy", "-movflags",
                         "+faststart", str(target)], cancel, target, reserve,
                 lambda t: report(min(.99, (done + t*.1)/total), "正在合成舞蹈合集"))
            merged = probe(ffmpeg, target, cancel=cancel)
            if (not merged["video"] or merged["audio"] != media["audio"] or
                    abs(merged["duration"] - duration) > max(.5, len(files)*.1)):
                raise ValueError("合集时长或音视频轨校验失败")
            files = [(target, f"{stem}-舞蹈合集")]
        check_cancelled(cancel)
        return [publish_export(f, folder, name, ext) for f, name in files]
