"""Saved defaults and settings."""

from __future__ import annotations

from flask import Blueprint, jsonify, redirect, render_template, request, url_for

import core.cascade_scheduler as cascade_scheduler
import core.local_year as local_year
import core.schedule_time as schedule_time
import core.settings_store as settings_store
import core.snapshot_scheduler as snapshot_scheduler
import core.tool_defaults as tool_defaults
import playlists.year_lists as year_lists_module
from web.appearance import BACKGROUNDS, FULL_SCREEN_LAYOUTS, THEMES, cover_background, full_screen_settings, theme
from web.defaults import stored_default

bp = Blueprint("settings", __name__)

# A saved default is a few hundred bytes; anything far bigger didn't come
# from this app's pages.
_MAX_DEFAULT_BODY = 64 * 1024


@bp.route("/defaults/<tool>", methods=["POST"])
def save_default(tool):
    """Saves (or, with a null body, clears) tool's default selection.
    POST + JSON only: the session cookie isn't sent on cross-site POSTs, and
    a cross-site JSON request would need a CORS preflight this app never
    approves - so only the app's own pages can call this."""
    if tool not in tool_defaults.TOOL_ENV_VARS:
        return jsonify({"error": "unknown_tool"}), 404
    if not request.is_json:
        return jsonify({"error": "expected_json"}), 415
    if request.content_length is None or request.content_length > _MAX_DEFAULT_BODY:
        return jsonify({"error": "too_large"}), 413
    try:
        value = tool_defaults.validate(tool, request.get_json())
    except ValueError as e:
        return jsonify({"error": "invalid", "detail": str(e)}), 400
    settings_store.put(f"default:{tool}", value)
    return jsonify({"default": value})


def _parse_hour(raw) -> int:
    try:
        hour = int(raw)
    except (TypeError, ValueError):
        raise ValueError("Pick an hour for every time.") from None
    if not 0 <= hour <= 23:
        raise ValueError("Hours must be between 0 and 23.")
    return hour


def _typed_year_lists(form) -> list[dict]:
    return year_lists_module.typed(
        form.getlist("year_list_year"), form.getlist("year_list_id"), form.getlist("year_list_name")
    )


# The Settings page's tabs, by their names in its address.
SETTINGS_TABS = {"appearance": "Appearance", "now-playing": "Now playing", "schedule": "Schedule"}


class _SettingsError(ValueError):
    """Something on the Settings page that can't be saved, and the tab it's on."""

    def __init__(self, tab: str, message: str) -> None:
        super().__init__(message)
        self.tab = tab


def _parse_settings_form(form) -> dict:
    theme = form.get("theme")
    if theme not in THEMES:
        raise _SettingsError("appearance", "Pick a theme.")
    layout = form.get("full_screen_layout")
    if layout not in FULL_SCREEN_LAYOUTS:
        raise _SettingsError("now-playing", "Pick a full-screen layout.")
    try:
        year_lists = year_lists_module.parse(_typed_year_lists(form))
    except ValueError as e:
        raise _SettingsError("now-playing", str(e)) from None
    try:
        schedule = _parse_schedule_form(form)
    except ValueError as e:
        raise _SettingsError("schedule", str(e)) from None
    return {
        "theme": theme,
        "cover_background": form.get("cover_background") == "on",
        "full_screen_layout": layout,
        "full_screen_facts": form.get("full_screen_facts") == "on",
        year_lists_module.KEY: year_lists,
        **schedule,
    }


def _parse_schedule_form(form) -> dict:
    enabled = form.get("cascade_auto_enabled") == "on"
    schedule = {}
    if form.get("cascade_schedule_mode") == "days":
        days = cascade_scheduler.schedule_settings()["days"]
        schedule = {d: _parse_hour(form.get(f"day_hour_{d}")) for d in days if form.get(f"day_{d}") == "on"}
        if enabled and not schedule:  # the days can't be seen while it's off
            raise ValueError("Pick at least one day, or choose every day.")
    return {
        "cascade_auto_enabled": enabled,
        "cascade_auto_hour": _parse_hour(form.get("cascade_auto_hour")),
        "cascade_auto_schedule": schedule,
        "snapshot_hour": _parse_hour(form.get("snapshot_hour")),
        local_year.ZONE_KEY: local_year.parse_zone(form.get("time_zone")),
        # What the page showed the hours in, as the time zone can become known after.
        schedule_time.LOCAL_KEY: form.get("hours_in") == "local",
    }


def _saved_settings() -> dict:
    """What the Settings page shows. _typed_settings has the same keys."""
    scan = cascade_scheduler.schedule_settings()
    hour = schedule_time.shown(scan["hour"])[1]
    by_day = {}
    for day, day_hour in scan["schedule"].items():
        weekday, there = schedule_time.shown(day_hour, scan["days"].index(day))
        by_day[scan["days"][weekday]] = there
    return {
        "theme": theme()["name"],
        "cover_background": cover_background(),
        "full_screen": full_screen_settings(),
        "year_lists": year_lists_module.linked(),
        "scan": {
            "enabled": scan["enabled"],
            "on_days": bool(by_day),
            "hour": hour,
            "days": {d: {"on": d in by_day, "hour": by_day.get(d, hour)} for d in scan["days"]},
        },
        "snapshot_hour": schedule_time.shown(snapshot_scheduler.configured_hour())[1],
        "time_zone": local_year.chosen_zone(),
        "hours_in_local": schedule_time.zone() is not None,
    }


def _typed_settings(form) -> dict:
    """What was filled in, to show again when it couldn't be saved."""

    def hour(name: str) -> int | None:
        return form.get(name, type=int)

    return {
        "theme": form.get("theme"),
        "cover_background": form.get("cover_background") == "on",
        "full_screen": {"layout": form.get("full_screen_layout"), "facts": form.get("full_screen_facts") == "on"},
        "year_lists": _typed_year_lists(form),
        "scan": {
            "enabled": form.get("cascade_auto_enabled") == "on",
            "on_days": form.get("cascade_schedule_mode") == "days",
            "hour": hour("cascade_auto_hour"),
            "days": {
                d: {"on": form.get(f"day_{d}") == "on", "hour": hour(f"day_hour_{d}")}
                for d in cascade_scheduler.schedule_settings()["days"]
            },
        },
        "snapshot_hour": hour("snapshot_hour"),
        "time_zone": form.get("time_zone"),
        "hours_in_local": form.get("hours_in") == "local",
    }


@bp.route("/settings", methods=["GET", "POST"])
def page():
    error = None
    tab = request.values.get("tab")
    if tab not in SETTINGS_TABS:
        tab = next(iter(SETTINGS_TABS))
    if request.method == "POST":
        try:
            new_settings = _parse_settings_form(request.form)
        except _SettingsError as e:
            error, tab = str(e), e.tab
        else:
            for key, value in new_settings.items():
                settings_store.put(key, value)
            return redirect(url_for("settings.page", tab=tab, saved=1))
    return render_template(
        "settings.html",
        settings=_typed_settings(request.form) if error else _saved_settings(),
        themes=THEMES,
        backgrounds=BACKGROUNDS,
        full_screen_layouts=FULL_SCREEN_LAYOUTS,
        tabs=SETTINGS_TABS,
        zip=zip,
        tab=tab,
        has_cascade_default=bool(stored_default("cascade")),
        error=error,
        saved=request.args.get("saved") == "1" and error is None,
    )


@bp.route("/settings/browser-time-zone", methods=["POST"])
def save_browser_time_zone():
    """Sent by static/time_zone.js. JSON only, for the same reason as
    save_default."""
    if not request.is_json:
        return jsonify({"error": "expected_json"}), 415
    sent = request.get_json()
    if not isinstance(sent, dict):
        return jsonify({"error": "invalid"}), 400
    try:
        local_year.save_offset(sent.get("offset"))
        if sent.get("zone") is not None:
            local_year.save_browser_zone(sent["zone"])
    except ValueError as e:
        return jsonify({"error": "invalid", "detail": str(e)}), 400
    return jsonify({"ok": True})
