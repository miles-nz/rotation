from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import core.settings_store as settings_store

# The year where you are, not where the server is: a host running on UTC would
# otherwise start the new year hours early or late. The time zone is the one
# picked on the Settings page, or the browser's when that's left on automatic.
#
# Scheduled scans have no browser to ask, so static/time_zone.js works out the
# zone's offset and saves it whenever a page is opened. What's saved is how
# many minutes ahead of UTC it is at midnight on 1 January (so summer time is
# already in it), which is the only moment these need.
OFFSET_KEY = "new_year_utc_offset"
ZONE_KEY = "time_zone"
# The zone of the browser the app was last opened in, for core/schedule_time.py.
BROWSER_ZONE_KEY = "browser_time_zone"

_ZONE_NAME = re.compile(r"[A-Za-z0-9_+\-/]{1,64}")


def chosen_zone() -> str | None:
    """The time zone picked in Settings, e.g. "Pacific/Auckland", or None to
    use the browser's."""
    return settings_store.get(ZONE_KEY)


def browser_zone() -> str | None:
    return settings_store.get(BROWSER_ZONE_KEY)


def save_browser_zone(name) -> None:
    if not isinstance(name, str) or not _ZONE_NAME.fullmatch(name):
        raise ValueError("zone must be a time zone's name")
    settings_store.put(BROWSER_ZONE_KEY, name)


def parse_zone(value: str | None) -> str | None:
    """The Settings form's time zone. Only its shape is checked here: browsers
    know the list of zones, and offer it."""
    if not value:
        return None
    if not _ZONE_NAME.fullmatch(value):
        raise ValueError("Pick a time zone from the list.")
    return value


def saved_offset() -> int | None:
    return settings_store.get(OFFSET_KEY)


def save_offset(minutes) -> None:
    # The world's time zones run from UTC-12 to UTC+14.
    if type(minutes) is not int or not -12 * 60 <= minutes <= 14 * 60:
        raise ValueError("offset must be a whole number of minutes between -720 and 840")
    settings_store.put(OFFSET_KEY, minutes)


def current_year(now: datetime | None = None) -> int:
    """The year it is now (or at `now`, which needs a time zone)."""
    now = now or datetime.now(timezone.utc)
    offset = saved_offset()
    if offset is None:
        return now.astimezone().year  # never opened in a browser: the server's own time zone
    return (now.astimezone(timezone.utc) + timedelta(minutes=offset)).year


def year_start(year: int) -> int:
    """Unix timestamp of midnight on 1 January."""
    offset = saved_offset()
    if offset is None:
        return int(datetime(year, 1, 1).timestamp())
    return int((datetime(year, 1, 1, tzinfo=timezone.utc) - timedelta(minutes=offset)).timestamp())
