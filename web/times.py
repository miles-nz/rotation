"""Lengths and times in words."""

from __future__ import annotations

import time


def format_duration(duration_ms) -> str:
    if duration_ms is None:
        return ""
    total_seconds = int(duration_ms) // 1000
    return f"{total_seconds // 60}:{total_seconds % 60:02d}"


def ago(seconds: int | None) -> str:
    if not seconds:
        return ""
    gone = max(0, int(time.time()) - seconds)
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if gone >= size:
            count = gone // size
            return f"{count} {unit}{'s' if count != 1 else ''} ago"
    return "just now"
