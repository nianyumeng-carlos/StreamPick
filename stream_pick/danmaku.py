"""Opt-in, per-segment rolling ASS subtitles. Network failures never stop video capture."""
from __future__ import annotations

import html
import logging
import os
import shutil
import threading
import time
import unicodedata
import uuid
from pathlib import Path

from . import huya_chat, web_chat

log = logging.getLogger("stream_pick")
PROVIDERS = {"huya": huya_chat.listen, **dict.fromkeys(web_chat.HOSTS, web_chat.listen)}
SIGNATURE = "[Script Info]\n; StreamPick Danmaku 1\n"
HEADER = SIGNATURE + """ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Flow,Microsoft YaHei,40,&H00FFFFFF,&H00FFFFFF,&H00261A10,&H60000000,-1,0,0,0,100,100,0,0,1,2,1,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def managed(path):
    try:
        if path.is_symlink() or not path.is_file():
            return False
        with path.open("r", encoding="utf-8-sig") as f:
            return f.read(len(SIGNATURE)) == SIGNATURE
    except (OSError, UnicodeError):
        return False


def clean(value):
    """Disallow line breaks, overrides and ASS escape sequences in public chat."""
    text = html.unescape(value[:1024])
    text = "".join(c if not unicodedata.category(c).startswith("C") else " " for c in text)
    text = " ".join(text.split()).translate(str.maketrans({"{": "｛", "}": "｝", "\\": "＼"}))
    return text[:120]


def stamp(seconds):
    minutes, cs = divmod(round(max(0., seconds)*100), 6000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02d}:{cs//100:02d}.{cs%100:02d}"


def seconds(value):
    h, m, s = value.split(":")
    return int(h)*3600 + int(m)*60 + float(s)


class Flow:
    """Uniform speed keeps short comments from overtaking longer ones in the same lane."""
    def __init__(self):
        self.available = [0.] * 10

    def line(self, t, text):
        text = clean(text)
        if not text:
            return ""
        lane = min(range(len(self.available)), key=self.available.__getitem__)
        width = 40 + sum(45 if unicodedata.east_asian_width(c) in "FWA" else 27 for c in text)
        self.available[lane] = max(self.available[lane], t) + (width+64)/310
        y = 28 + lane*49
        end = t + (1920+width)/310
        return (f"Dialogue: 0,{stamp(t)},{stamp(end)},Flow,,0,0,0,,"
                f"{{\\move(1920,{y},-{width},{y},0,{round((end-t)*1000)})}}{text}\n")


def fingerprint(path):
    st = path.lstat()
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


class ChatTrack:
    """One output stream, even if the option is toggled repeatedly while recording."""
    def __init__(self, path, info, proxy, clock, *, pool=None):
        self.pool = pool
        self.path = path.with_suffix(".ass")
        self.info, self.proxy, self.clock = info, proxy, clock
        self.lock = threading.Lock()
        self.stop = self.output = None
        self.flow = Flow()
        self.state = ""
        self.count = 0
        self.closed = False
        self.failed = False

    def enable(self, enabled):
        if self.closed or self.failed or enabled == (self.stop is not None):
            return
        with self.lock:
            if self.stop:
                self.stop.set()
                self.stop = None
                self.state = ""
            elif enabled:
                if self.info.platform not in PROVIDERS:
                    self.state = "平台暂不支持"
                    return
                self.stop = threading.Event()
                self.state = "连接中"
                try:
                    threading.Thread(target=self._run, args=(self.stop,), name="danmaku", daemon=True).start()
                except RuntimeError:
                    self.state = "启动失败"

    def _run(self, stop):
        def status(value):
            with self.lock:
                if not stop.is_set():
                    self.state = value

        def receive(text):
            with self.lock:
                if stop.is_set():
                    return
                line = self.flow.line(self.clock(), text)
                if not line:
                    return
                try:
                    if self.output is None:
                        self.output = self.path.open("x", encoding="utf-8-sig", newline="\n")
                        self.output.write(HEADER)
                    self.output.write(line)
                    self.output.flush()
                    self.count += 1
                except OSError as exc:
                    self.failed = True
                    self.state = "同名字幕已存在" if isinstance(exc, FileExistsError) else "写入失败"
                    stop.set()
                    log.warning("弹幕%s，视频继续录制", self.state)

        delay = 2
        while not stop.is_set():
            begin = time.monotonic()
            try:
                provider = PROVIDERS[self.info.platform]
                options = {"pool": self.pool, "status": status} if provider is web_chat.listen else {}
                provider(self.info, self.proxy, stop, lambda: status("已连接"), receive, **options)
            except Exception as exc:
                if not stop.is_set():
                    log.debug("弹幕连接暂不可用 (%s)", type(exc).__name__)
            if not stop.is_set():
                status("重连中")
                if time.monotonic()-begin > 60:
                    delay = 2
                stop.wait(delay)
                delay = min(60, delay*2)

    def close(self):
        # Fence late callbacks before the recorder can merge or rotate a segment.
        with self.lock:
            self.closed = True
            if self.stop:
                self.stop.set()
            if self.output:
                try:
                    self.output.close()
                    if self.count and not self.failed:
                        return fingerprint(self.path)
                except OSError:
                    log.warning("关闭弹幕文件失败，视频仍保留")
        return None


def merge(group, inputs):
    """Only re-time subtitles owned by this session. Never replace a foreign file."""
    if not any(s.chat_stamp for s in group):
        return
    files = [Path(s.path).with_suffix(".ass") for s in group]
    dest = files[0]
    tmp = dest.with_name(f".streampick-{uuid.uuid4().hex}.ass")
    try:
        with tmp.open("x", encoding="utf-8-sig", newline="\n") as out:
            out.write(HEADER)
            offset = 0.
            for segment, path, media in zip(group, files, inputs):
                length = media["duration"]
                if segment.chat_stamp:
                    if not managed(path) or fingerprint(path) != segment.chat_stamp:
                        raise ValueError("字幕已改变")
                    with path.open("r", encoding="utf-8-sig") as src:
                        for line in src:
                            if not line.startswith("Dialogue: "):
                                continue
                            head, start, end, payload = line.split(",", 3)
                            a, b = seconds(start), seconds(end)
                            if a < length:
                                out.write(f"{head},{stamp(offset+a)},{stamp(offset+min(b, length))},{payload}")
                offset += length
        if group[0].chat_stamp:
            if fingerprint(dest) != group[0].chat_stamp:
                raise ValueError("首条字幕已改变")
            os.replace(tmp, dest)
        elif os.name == "nt":
            tmp.rename(dest)
        else:
            os.link(tmp, dest)
        for segment, file in zip(group[1:], files[1:]):
            if (segment.chat_stamp and not Path(segment.path).exists()
                    and fingerprint(file) == segment.chat_stamp):
                file.unlink()
    except (ValueError, OSError):
        log.warning("断流弹幕未能完整合并，保留剩余字幕文件")
    finally:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass


def track_stamp(video):
    path = Path(video).with_suffix(".ass")
    try:
        return fingerprint(path) if managed(path) else None
    except OSError:
        return None


def stage(video, tmp, expected):
    """Use a fixed relative filter name even for Windows paths with punctuation."""
    if not expected or track_stamp(video) != tuple(expected):
        raise ValueError("弹幕已更改或缺失，请重新选择原片")
    shutil.copyfile(Path(video).with_suffix(".ass"), Path(tmp) / "chat.ass")
    if track_stamp(video) != tuple(expected):
        raise ValueError("弹幕文件发生变化")


def overlay(start):
    # Input seeking rebases timestamps. Restore the media clock for libass only.
    return f"setpts=PTS+{start:.6f}/TB,ass=chat.ass,setpts=PTS-{start:.6f}/TB"
