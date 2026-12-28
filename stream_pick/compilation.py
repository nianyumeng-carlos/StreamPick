"""Build one local MP4 from independent recordings. Never modify the inputs."""
from __future__ import annotations

import re
import tempfile
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path

from . import clips, danmaku
from .media import check_space, probe, source_revision
from .naming import sanitize_component

_DEFAULT = re.compile(r"^录制-(.+?)-(\d{8}-\d{6})-\d{3,}(?:-|$)")


def recording_info(row):
    """Old scans have no room metadata. Prefer the original recording start over mtime."""
    path = Path(row["path"])
    match = _DEFAULT.match(path.stem)
    room = row.get("room") or (match[1] if match else "")
    room = room.replace("：", ":")
    name = row.get("name") or ""
    if not name and room:
        prefix = sanitize_component(room) + "-"
        if path.parent.name.startswith(prefix):
            name = path.parent.name[len(prefix):]
    if row.get("started"):
        return room, name, datetime.fromtimestamp(row["started"])
    if match:
        try:
            return room, name, datetime.strptime(match[2], "%Y%m%d-%H%M%S")
        except ValueError:
            pass
    return room, name, datetime.fromtimestamp(row["stamp"] / 1e9)


def chronological(row):
    return recording_info(row)[2], Path(row["path"]).name.casefold()


def same_day(anchor, rows):
    """Never infer a shared identity from an empty room, display name or folder alone."""
    room, _, start = recording_info(anchor)
    if not room or Path(anchor["path"]).stem.endswith("-预录"):
        return [anchor]
    matches = []
    for row in rows:
        other, _, stamp = recording_info(row)
        if (other == room and stamp.date() == start.date()
                and not Path(row["path"]).stem.endswith("-预录")):
            matches.append(row)
    return sorted(matches, key=chronological)


@dataclass
class Source:
    path: Path
    stamp: int
    size: int
    room: str
    name: str
    start: datetime
    media: dict
    marks: list
    chat_stamp: tuple | None = None
    revision: str | None = None

    def spans(self, marked):
        return self.marks if marked else [(0.0, self.media["duration"])]

    def duration(self, marked):
        return sum(b - a for a, b in self.spans(marked))

    def verify(self, active):
        if self.path in active:
            raise ValueError(f"请等待录制或合并结束 · {self.path.name}")
        if self.revision != source_revision(self.path, self.stamp, self.size):
            raise ValueError(f"原片已变化，请重新选择 · {self.path.name}")


def prepare(ffmpeg, rows, library, active_paths, cancel, report, *, load_edits=True):
    """Probe selected files off the GUI thread. Manual marks override automatic ones."""
    sources = []
    active = active_paths()
    seen = set()
    for index, row in enumerate(rows):
        clips.check_cancelled(cancel)
        path = Path(row["path"]).resolve()
        if path in seen:
            continue
        seen.add(path)
        report(index / len(rows), f"读取视频 {index + 1}/{len(rows)}")
        try:
            stat = path.stat()
        except OSError as exc:
            raise ValueError("原片暂不可用，请恢复原件后重试或重新选择。") from exc
        stamp, size = stat.st_mtime_ns, stat.st_size
        if row.get("stamp", stamp) != stamp or row.get("size", size) != size:
            raise ValueError(f"原片已变化，请刷新录播库 · {path.name}")
        if path in active:
            raise ValueError(f"请等待录制或合并结束 · {path.name}")
        revision = source_revision(path, stamp, size)
        if row.get("source_revision", revision) != revision:
            raise ValueError("原片已变化，请重新选择后再导出。")
        media = probe(ffmpeg, path, detailed=True, cancel=cancel)
        if not media["video"]:
            raise ValueError(f"未找到视频轨道 · {path.name}")
        edits = []
        if load_edits:
            edits, samples, sensitivity = library.timeline(path, stamp, size)
            if edits is None:
                edits = clips.highlights(samples or [], media["duration"], sensitivity)
        marks = clips.normalize_ranges(edits, media["duration"])
        source = Source(path, stamp, size, *recording_info(dict(row, stamp=stamp)), media, marks)
        source.revision = revision
        if load_edits:
            source.chat_stamp = danmaku.track_stamp(path)
        source.verify(active)
        sources.append(source)
    clips.check_cancelled(cancel)
    return sorted(sources, key=lambda s: (s.start, s.path.name.casefold()))


def default_name(sources):
    source = sources[0]
    one_room = source.room and all(s.room == source.room for s in sources)
    title = (source.name or source.room) if one_room else "拾流"
    dates = sorted({s.start.date() for s in sources})
    day = str(dates[0]) if len(dates) == 1 else f"{dates[0]}至{dates[-1]}"
    return sanitize_component(f"{title} · {day} · 舞蹈合集", max_len=90)


def can_copy(sources):
    """Conservative fast path. Unknown codec headers/time bases take the safe path."""
    tracks = sources[0].media["streams"]
    if [s.get("codec_name") for s in tracks] not in (["h264"], ["h264", "aac"]):
        return False
    if not all(s.get("extradata_hash") and s.get("time_base") for s in tracks):
        return False
    return all(s.media["streams"] == tracks for s in sources)


def _validate(ffmpeg, output, seconds, audio, count, cancel):
    info = probe(ffmpeg, output, cancel=cancel)
    if (not info["video"] or audio != info["audio"]
            or abs(info["duration"] - seconds) > max(0.45, 0.09 * count)):
        raise ValueError("合集时长或音视频轨校验失败，请检查源文件")
    return info["duration"]


def chapter_text(parts, lengths):
    """Use measured fragment durations so AAC padding does not accumulate."""
    blocks = [";FFMETADATA1"]
    offset = 0.
    for i, ((source, start, _), length) in enumerate(zip(parts, lengths), 1):
        begin = round(offset * 1000)
        offset += length
        when = source.start + timedelta(seconds=start)
        blocks.extend(["[CHAPTER]", "TIMEBASE=1/1000", f"START={begin}", f"END={round(offset*1000)}",
                       f"title={i:02d} · {when:%m-%d %H:%M:%S}"])
    return "\n".join(blocks) + "\n"


def _join(ffmpeg, base, files, target, seconds, audio, cancel, reserve, chapters, update):
    lines = []
    for path in files:
        text = path.resolve().as_posix()
        if "\n" in text or "\r" in text:
            raise ValueError("文件名含有换行符，请重命名后重试")
        lines.append("file '" + text.replace("'", "'\\''") + "'\n")
    listing = target.with_suffix(".ffconcat")
    listing.write_text("".join(lines), encoding="utf8")
    metadata = target.with_suffix(".ffmeta")
    metadata.write_text(chapters, encoding="utf8")
    # AAC encoder delay may overlap a packet at the join. Let the muxer correct
    # the boundary timestamp, then check the resulting duration and tracks.
    cmd = base + ["-protocol_whitelist", "file", "-f", "concat", "-safe", "0",
                  "-i", str(listing), "-f", "ffmetadata", "-i", str(metadata),
                  "-map_chapters", "1", "-map", "0:v:0", "-map", "0:a:0?",
                  "-c", "copy", "-movflags", "+faststart", str(target)]
    clips.run_export(cmd, cancel, target, reserve, update)
    _validate(ffmpeg, target, seconds, audio, len(files), cancel)


def _normalize(ffmpeg, base, parts, tmp, total, audio, cancel, reserve, report, burn):
    # Decode one input at a time so a full day does not require dozens of open decoders.
    first = next(s for s in parts[0][0].media["streams"] if s["codec_type"] == "video")
    w, h = first["width"], first["height"]
    if any(int(d.get("rotation", 0)) % 180 for d in first.get("side_data_list", [])):
        w, h = h, w
    w, h = w + w % 2, h + h % 2
    vf = (f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
          f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=30")
    files, lengths = [], []
    done = 0.0
    staged = None
    for i, (source, start, end) in enumerate(parts, 1):
        seconds = end - start
        target = tmp / f"part-{i:05d}.mp4"
        cmd = base + ["-xerror", *clips.seek_input(start), "-i", str(source.path)]
        if audio and not source.media["audio"]:
            cmd += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        render = burn and source.chat_stamp
        if render and staged != source.path:
            danmaku.stage(source.path, tmp, source.chat_stamp)
            staged = source.path
        filters = vf + "," + danmaku.overlay(start) if render else vf
        cmd += ["-t", str(seconds), "-map", "0:v:0", "-vf", filters, "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "18", "-threads", "4"]
        if audio:
            cmd += ["-map", "0:a:0" if source.media["audio"] else "1:a:0",
                    "-af", "aresample=48000:async=1:first_pts=0,apad", "-ac", "2",
                    "-c:a", "aac", "-b:a", "192k"]
        clips.run_export(cmd + [str(target)], cancel, target, reserve,
                         lambda t: report(.93 * (done + min(seconds, t)) / total,
                                          f"统一画面和声音 {i}/{len(parts)}"), cwd=tmp if render else None)
        lengths.append(_validate(ffmpeg, target, seconds, audio, 1, cancel))
        files.append(target)
        done += seconds
    return files, lengths


def export(ffmpeg, sources, folder, name, cancel, report, *, active_paths, marked=False, reserve=1024, burn=False):
    """Validate in a temporary directory, then publish one collision-safe file."""
    clips.check_cancelled(cancel)
    if len(sources) < 2 or len({s.path for s in sources}) != len(sources):
        raise ValueError("请至少选择两个不同的视频")
    if marked and not all(s.marks for s in sources):
        raise ValueError("部分视频没有舞段，请先标记、移除该视频或选择完整录播")
    name = name.strip()
    if name.lower().endswith(".mp4"):
        name = name[:-4]
    if not name.strip():
        raise ValueError("请填写合集名称")
    stem = sanitize_component(name, max_len=110)
    active = active_paths()
    for source in sources:
        source.verify(active)
    parts = [(s, a, b) for s in sources for a, b in s.spans(marked)]
    seconds = sum(b - a for _, a, b in parts)
    audio = any(s.media["audio"] for s in sources)
    if burn and not any(s.chat_stamp for s in sources):
        raise ValueError("这些视频没有可用的拾流弹幕")
    fast = not burn and not marked and can_copy(sources)
    folder = Path(folder).resolve()
    check_space(folder, reserve, sum(s.size for s in sources) if fast else 0)
    folder.mkdir(exist_ok=True, parents=True)
    base = [str(ffmpeg), "-v", "error", "-nostdin", "-n", "-progress", "pipe:1"]
    with tempfile.TemporaryDirectory(dir=folder, prefix=".streampick-") as directory:
        tmp = Path(directory)
        if fast:
            target = tmp / "joined.mp4"
            try:
                _join(ffmpeg, base, [s.path for s in sources], target, seconds, audio,
                      cancel, reserve, chapter_text(parts, [s.media["duration"] for s in sources]),
                      lambda t: report(min(.99, t / seconds), "无损拼接中"))
            except (RuntimeError, ValueError):
                clips.check_cancelled(cancel)
                target.unlink(missing_ok=True)
                report(0, "原始时间戳或编码不兼容，正在转换")
                fast = False
        if not fast:
            files, lengths = _normalize(ffmpeg, base, parts, tmp, seconds, audio, cancel, reserve, report, burn)
            check_space(folder, reserve, sum(p.stat().st_size for p in files))
            target = tmp / "converted.mp4"
            _join(ffmpeg, base, files, target, seconds, audio, cancel, reserve,
                  chapter_text(parts, lengths), lambda t: report(min(.99, .93 + .07 * t / seconds), "正在写入合集"))
        active = active_paths()
        for source in sources:
            source.verify(active)
        clips.check_cancelled(cancel)
        return clips.publish_export(target, folder, stem, ".mp4")
