"""Daily local-time windows for automatic capture. Manual capture is independent."""
from __future__ import annotations

import re
from datetime import datetime
from functools import lru_cache


@lru_cache(maxsize=256)
def windows(text: str):
    if not text.strip():
        return ()
    parsed = []
    for token in re.split("[,，]", text):
        match = re.fullmatch(r"\s*([01]?\d|2[0-3]):([0-5]\d)\s*[-–]\s*([01]?\d|2[0-3]):([0-5]\d)\s*", token)
        if not match:
            raise ValueError("时段示例 18:30-02:00，多个时段用逗号隔开")
        h, m, hh, mm = map(int, match.groups())
        start, end = 60*h+m, 60*hh+mm
        if start == end:
            raise ValueError("开始与结束时间不能相同，全天请留空")
        parsed.append((start, end))
    return tuple(parsed)


def allowed(text: str, now: datetime | None = None):
    if not text:
        return True
    try:
        slots = windows(text)
    except ValueError:
        # A malformed hand-edited window must not silently start an all-day capture.
        return False
    now = now or datetime.now()
    t = now.hour*60 + now.minute
    return not slots or any(a <= t < b if a < b else t >= a or t < b for a, b in slots)
