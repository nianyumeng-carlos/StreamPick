"""Pure projections of the library for history, the daily desk and the editor."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from .clips import normalize_ranges
from .library import ScanStatus
from .compilation import recording_info


@dataclass(frozen=True)
class Entry:
    row: dict
    room: str
    name: str
    start: datetime
    title: str
    search: str

    @classmethod
    def from_row(cls, row):
        room, name, start = recording_info(row)
        title = f'{name}  {Path(row["path"]).name}'.strip()
        return cls(row, room, name, start, title, f"{title} {room} {start:%Y-%m-%d}".casefold())

    def matches(self, term, category, today):
        if term and term not in self.search:
            return False
        field = {"已有标记": "marked", "收藏": "favorite", "已反馈": "feedback", "有打点": "pinned", "有弹幕": "chat"}.get(category)
        if field:
            return bool(self.row.get(field))
        return category != "仅今天" or self.start.date() == today


@dataclass(frozen=True)
class Album:
    room: str
    name: str
    entries: tuple[Entry, ...]

    @property
    def day(self):
        return self.entries[0].start.date()

    @property
    def title(self):
        return self.name or self.room or "本地视频"

    @property
    def seconds(self):
        return sum(e.row.get("duration") or 0 for e in self.entries)


def catalog(rows, active=(), *, status=None):
    """Only finished, identifiable recordings can share an automatic compilation."""
    status = status or ScanStatus()
    by_day = defaultdict(lambda: defaultdict(list))
    for row in rows:
        path = Path(row["path"])
        if path in active or path.stem.endswith("-预录") or not status.visible(path):
            continue
        entry = Entry.from_row(row)
        key = (entry.room, "" if entry.room else str(path))
        by_day[entry.start.date()][key].append(entry)
    result: dict[date, list[Album]] = {}
    for day, groups in by_day.items():
        albums = []
        for (room, _), entries in groups.items():
            entries.sort(key=lambda e: (e.start, e.row["path"].casefold()))
            name = next((e.name for e in reversed(entries) if e.name), "")
            albums.append(Album(room, name, tuple(entries)))
        result[day] = sorted(albums, key=lambda a: (-len(a.entries), a.title, a.room))
    return result


def pin_ranges(pins, duration, before, after, existing=()):
    if not 0 <= before <= 600 or not 0 <= after <= 600 or before + after <= 0:
        raise ValueError("前后各可保留 0 到 600 秒，总时长须大于 0")
    result = [tuple(pair) for pair in existing]
    for t, _ in pins:
        a, b = max(0., t-before), min(duration, t+after)
        if b > a:
            result.append((a, b))
    return normalize_ranges(result, duration)
