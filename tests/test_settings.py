"""The Settings page: its tabs, saving it, and what happens when it can't be
saved. Themes and backgrounds are in test_theme.py."""

from __future__ import annotations

import re
from datetime import datetime, timezone

import pytest

import core.cascade_scheduler as cascade_scheduler
import core.local_year as local_year
import core.schedule_time as schedule_time
import core.settings_store as settings_store
import core.snapshot_scheduler as snapshot_scheduler

FORM = {
    "theme": "system", "full_screen_layout": "side", "cascade_auto_hour": "5", "snapshot_hour": "4", "hours_in": "local",
}


@pytest.fixture
def at(monkeypatch):
    """Sets the time, in UTC."""

    def set_time(*when: int) -> None:
        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(*when, tzinfo=timezone.utc).astimezone(tz)

        monkeypatch.setattr(schedule_time, "datetime", Clock)

    return set_time


def _shown_tab(html: str) -> str:
    shown = re.findall(r'<section data-tab="([\w-]+)" aria-label="[^"]*" >', html)
    assert len(shown) == 1
    assert re.search(r'data-tab="([\w-]+)" aria-current="page"', html)[1] == shown[0]
    return shown[0]


def _picked(html: str, name: str) -> str:
    return re.search(rf'<select name="{name}".*?</select>', html, re.S)[0].split('" selected')[0].rsplit('"', 1)[1]


def _save_bar(html: str) -> str:
    return re.search(r'<div class="action-bar[^>]*>', html)[0]


# --- Tabs and saving ---


@pytest.mark.parametrize("address, tab", [("", "appearance"), ("?tab=schedule", "schedule"), ("?tab=other", "appearance")])
def test_the_tab_in_the_address(demo_app, address, tab):
    assert _shown_tab(demo_app.browser.get(f"/settings{address}").text) == tab


def test_saving_goes_back_to_the_same_tab(demo_app):
    response = demo_app.browser.post("/settings", data={**FORM, "tab": "schedule"}, follow_redirects=True)
    assert _shown_tab(response.text) == "schedule"
    assert "data-saved hidden>" in _save_bar(response.text)
    assert "data-saved" not in _save_bar(demo_app.browser.get("/settings").text)


@pytest.mark.parametrize("wrong, tab", [
    ({"theme": "purple"}, "appearance"),
    ({"full_screen_layout": "round"}, "now-playing"),
    ({"year_list_year": "2024", "year_list_id": "", "year_list_name": ""}, "now-playing"),
    ({"snapshot_hour": "24"}, "schedule"),
    ({"time_zone": "not a zone"}, "schedule"),
    ({"cascade_auto_enabled": "on", "cascade_schedule_mode": "days"}, "schedule"),
])
def test_an_error_opens_the_tab_its_on(demo_app, wrong, tab):
    html = demo_app.browser.post("/settings", data={**FORM, "tab": "appearance", **wrong}).text
    assert 'role="alert"' in html
    assert _shown_tab(html) == tab
    assert settings_store.get("snapshot_hour") is None  # none of it was saved


def test_what_was_filled_in_is_kept_when_it_cant_be_saved(demo_app):
    html = demo_app.browser.post("/settings", data={
        "theme": "dark", "full_screen_layout": "edge", "time_zone": "Europe/London", "hours_in": "local",
        "cascade_auto_enabled": "on", "cascade_schedule_mode": "days", "cascade_auto_hour": "7", "day_hour_tue": "13", "snapshot_hour": "22",
        "year_list_year": "2024", "year_list_id": "a" * 22, "year_list_name": "Best of 2024",
    }).text
    assert "Pick at least one day" in html
    for name, value in [("theme", "dark"), ("full_screen_layout", "edge"), ("cascade_schedule_mode", "days")]:
        assert re.findall(rf'name="{name}" value="([\w-]+)" checked', html) == [value]
    for name, on in [("cascade_auto_enabled", True), ("cover_background", False), ("full_screen_facts", False)]:
        assert bool(re.search(rf'name="{name}" checked', html)) == on
    picked = {name: _picked(html, name) for name in ("cascade_auto_hour", "day_hour_tue", "snapshot_hour", "time_zone")}
    assert picked == {"cascade_auto_hour": "7", "day_hour_tue": "13", "snapshot_hour": "22", "time_zone": "Europe/London"}
    assert 'value="Best of 2024"' in html


def test_no_days_are_needed_while_the_scan_is_off(demo_app):
    """They can't be seen, so an error about them couldn't be put right."""
    assert demo_app.browser.post("/settings", data={**FORM, "cascade_schedule_mode": "days"}).status_code == 302


# --- The schedule's time zone ---


def test_hours_saved_in_utc_are_shown_in_your_time_zone(demo_app, at):
    at(2027, 1, 2, 0, 0)  # summer in Auckland, 13 hours ahead
    settings_store.put("cascade_auto_enabled", True)
    settings_store.put("cascade_auto_schedule", {"mon": 20, "sun": 5})
    settings_store.put("snapshot_hour", 4)
    page = demo_app.browser.get("/settings").text
    assert "04:00 UTC" in page and 'name="hours_in" value="utc"' in page  # until the zone's known
    assert "04:00 UTC" in demo_app.browser.get("/snapshots").text

    local_year.save_browser_zone("Pacific/Auckland")
    page = demo_app.browser.get("/settings").text
    assert " UTC" not in page.split('name="snapshot_hour"')[1].split("</select>")[0]
    assert 'name="hours_in" value="local"' in page
    assert _picked(page, "snapshot_hour") == "17"
    assert re.findall(r'name="day_(\w+)" checked', page) == ["tue", "sun"]
    assert (_picked(page, "day_hour_tue"), _picked(page, "day_hour_sun")) == ("9", "18")
    snapshots = demo_app.browser.get("/snapshots").text
    assert "17:00" in snapshots and "17:00 UTC" not in snapshots


def test_nothing_moves_until_settings_is_saved(demo_app, at):
    local_year.save_browser_zone("Pacific/Auckland")
    at(2027, 1, 4, 20, 30)  # 9:30 on Tuesday there
    assert (schedule_time.now().weekday(), schedule_time.now().hour) == (0, 20)
    form = {**FORM, "cascade_auto_enabled": "on", "cascade_schedule_mode": "days", "day_tue": "on", "day_hour_tue": "9"}
    assert demo_app.browser.post("/settings", data=form).status_code == 302
    assert (schedule_time.now().weekday(), schedule_time.now().hour) == (1, 9)
    assert schedule_time.shown(9, 1) == (1, 9)  # not moved a second time


def test_the_hour_stays_the_same_when_the_clocks_change(at):
    settings_store.put(schedule_time.LOCAL_KEY, True)
    settings_store.put(local_year.ZONE_KEY, "Pacific/Auckland")
    at(2027, 1, 1, 20, 0)
    assert schedule_time.now().hour == 9
    at(2027, 7, 1, 21, 0)
    assert schedule_time.now().hour == 9


def test_hours_stay_in_utc_without_a_time_zone_it_knows(at):
    settings_store.put(schedule_time.LOCAL_KEY, True)
    at(2027, 1, 1, 20, 0)
    for name in (None, "Mars/Olympus", "../etc/passwd"):
        settings_store.put(local_year.ZONE_KEY, name)
        assert schedule_time.zone() is None
        assert schedule_time.now().hour == 20


def test_a_run_counts_for_the_day_it_was_where_you_are(at):
    settings_store.put(schedule_time.LOCAL_KEY, True)
    settings_store.put(local_year.ZONE_KEY, "America/New_York")
    at(2027, 1, 3, 2, 0)  # 21:00 on the 2nd there
    last = schedule_time.mark()
    assert schedule_time.ran_today(last, schedule_time.now())
    at(2027, 1, 3, 20, 0)
    assert not schedule_time.ran_today(last, schedule_time.now())
    assert schedule_time.ran_today({"date": "2027-01-03"}, schedule_time.now())  # from before ran_at was kept
    assert not schedule_time.ran_today(None, schedule_time.now())


def test_the_scan_and_snapshot_run_once_at_your_time(monkeypatch, at):
    settings_store.put(schedule_time.LOCAL_KEY, True)
    settings_store.put(local_year.ZONE_KEY, "Pacific/Auckland")
    settings_store.put("cascade_auto_enabled", True)
    settings_store.put("cascade_auto_schedule", {"tue": 9})
    settings_store.put("snapshot_hour", 9)
    ran = []

    def scan(steps) -> None:
        ran.append("scan")
        cascade_scheduler._mark_ran_today()

    monkeypatch.setattr(cascade_scheduler, "run_daily_scan", scan)
    monkeypatch.setattr(snapshot_scheduler, "get_authenticated_client", lambda **kwargs: object())
    monkeypatch.setattr(snapshot_scheduler.snapshots_module, "take_snapshots", lambda sp: ran.append("snapshot"))

    def check() -> list[str]:
        ran.clear()
        cascade_scheduler._maybe_run(None)
        snapshot_scheduler._maybe_run()
        return list(ran)

    at(2027, 1, 4, 19, 55)  # 8:55 on Tuesday
    assert check() == []
    at(2027, 1, 4, 20, 0)
    assert check() == ["scan", "snapshot"]
    assert check() == []
    at(2027, 1, 5, 20, 0)  # Wednesday
    assert check() == ["snapshot"]


def test_the_browser_says_its_time_zone(demo_app):
    def send(body) -> int:
        return demo_app.browser.post("/settings/browser-time-zone", json=body).status_code

    assert send({"offset": 780, "zone": "Pacific/Auckland"}) == 200
    assert (local_year.saved_offset(), local_year.browser_zone()) == (780, "Pacific/Auckland")
    assert send({"offset": 0, "zone": None}) == 200
    assert (local_year.saved_offset(), local_year.browser_zone()) == (0, "Pacific/Auckland")
    for wrong in (780, {}, {"offset": 900}, {"offset": 0, "zone": "a zone"}, {"offset": 0, "zone": 1}):
        assert send(wrong) == 400
    settings_store.put(local_year.ZONE_KEY, "Europe/London")  # what's picked wins
    assert str(schedule_time.zone()) == "Europe/London"


def test_leaving_without_saving_asks_first(demo_app):
    """settings.js puts the link that was pressed in the modal's main button."""
    html = demo_app.browser.get("/settings").text
    modal = html.split('<dialog class="modal" id="leave"')[1].split("</dialog>")[0]
    assert "Leave without saving?" in modal and "data-close" in modal
    assert len(re.findall(r"<a [^>]*href=", modal)) == 1
