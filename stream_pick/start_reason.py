"""Small, version-independent vocabulary. Never store detector messages or frames."""
from __future__ import annotations

_MODES = {
    "manual": "手动开录 · 强制模式，跳过自动条件",
    "batch": "手动批量开录 · 强制模式，跳过自动条件",
    "force": "沿用手动强制状态 · 跳过自动条件",
    "auto": "全程自动 · 直播可录，时段允许",
    "replay": "全程自动 · 允许录制轮播，时段允许",
    "dance": "舞蹈自动 · 时段允许，触发分数未知",
}
UNKNOWN = "未知（没有可靠的开录记录）"


def dance_code(opening):
    """Capture the opening decision, never the latest score during the tail."""
    if type(opening) is tuple and len(opening) == 3:
        score, threshold, seconds = opening
        if (all(type(x) in (int, float) and 0 < x <= 86400 for x in opening)
                and threshold <= score <= 1):
            return f"d1|{score:.6f}|{threshold:.6f}|{seconds:.6f}"
    return "dance"


def safe_code(code):
    if type(code) is not str or len(code) > 48:
        return None
    if code in _MODES:
        return code
    if code.startswith("d1|"):
        try:
            values = tuple(map(float, code.split("|")[1:]))
            if dance_code(values) == code:
                return code
        except ValueError:
            pass
    return None


def describe(code):
    code = safe_code(code)
    if not code:
        return UNKNOWN
    if code in _MODES:
        return _MODES[code]
    score, threshold, seconds = map(float, code.split("|")[1:])
    return (f"舞蹈自动 · 时段允许 · 连续达标至少 {seconds:g} 秒"
            f" · 触发分 {score:g} ≥ {threshold:g}")
