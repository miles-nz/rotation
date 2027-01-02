from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import core.local_year as local_year
import core.settings_store as settings_store

# What time it is for the daily scan and snapshot: in your time zone, so they
# stay at the same time when the clocks change and "Monday" is your Monday.
#
# Their hours used to be in UTC, and still are until Settings is next saved,
# which shows them in your time zone and then keeps them that way. So nothing
# moves until then. They also stay in UTC if your time zone isn't known, as
# before the app has been opened in a browser.
LOCAL_KEY = "schedule_in_local_time"


def zone() -> ZoneInfo | None:
    """The time zone picked in Settings, or the browser's on automatic."""
    name = local_year.chosen_zone() or local_year.browser_zone()
    if not name:
        return None
    try:
        return ZoneInfo(name)
    except (KeyError, ValueError, OSError):
        return None  # one only the browser knows


def _in_use() -> ZoneInfo | None:
    """The time zone the saved hours are in, or None for UTC."""
    return zone() if settings_store.get(LOCAL_KEY) is True else None


def now() -> datetime:
    """The time to compare the saved hours with."""
    return datetime.now(_in_use() or timezone.utc)


def describe() -> str:
    """For the log."""
    return str(_in_use() or "UTC")


def shown(hour: int, weekday: int | None = None) -> tuple[int | None, int]:
    """A saved weekday (Monday=0) and hour as they are in your time zone, which
    can be a different day. In a zone that's half an hour out, it's the hour it
    falls in."""
    there = zone()
    if there is None or _in_use():
        return weekday, hour
    at = datetime.now(timezone.utc).replace(hour=hour, minute=0, second=0, microsecond=0)
    if weekday is None:
        return None, at.astimezone(there).hour
    at = (at + timedelta(days=(weekday - at.weekday()) % 7)).astimezone(there)
    return at.weekday(), at.hour


def ran_today(last: dict | None, at: datetime) -> bool:
    """Whether a run was on the day it is at `at`. last is {"ran_at": when it
    was}, or only {"date": its day} if it was before that was kept."""
    if not last:
        return False
    try:
        return datetime.fromisoformat(last["ran_at"]).astimezone(at.tzinfo).date() == at.date()
    except (KeyError, TypeError, ValueError):
        return last.get("date") == at.date().isoformat()


def mark() -> dict:
    """What ran_today reads, for a run that's just been."""
    return {"date": now().date().isoformat(), "ran_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
