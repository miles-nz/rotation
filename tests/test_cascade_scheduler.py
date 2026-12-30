"""Turning the daily Cascade scan on and off while the app is running."""

from __future__ import annotations

import pytest

import core.cascade_scheduler as cascade_scheduler
import core.settings_store as settings_store


@pytest.fixture
def scans(monkeypatch) -> list:
    """The scans that ran. One is due at any time of day."""
    settings_store.put("cascade_auto_hour", 0)
    ran = []
    monkeypatch.setattr(cascade_scheduler, "run_daily_scan", ran.append)
    return ran


def test_the_switch_takes_effect_at_the_next_check(scans):
    cascade_scheduler._maybe_run("steps")
    assert scans == []  # off until it's turned on
    settings_store.put("cascade_auto_enabled", True)
    cascade_scheduler._maybe_run("steps")
    assert scans == ["steps"]
    settings_store.put("cascade_auto_enabled", False)
    cascade_scheduler._maybe_run("steps")
    assert scans == ["steps"]


@pytest.mark.parametrize("enabled", [True, False])
@pytest.mark.parametrize("owner", ["owner", None])
def test_the_scheduler_only_needs_an_owner_to_start(real_start_scheduler, monkeypatch, enabled, owner):
    started = []

    class Thread:
        def __init__(self, **kwargs):
            pass

        def start(self):
            started.append(True)

    monkeypatch.setattr(cascade_scheduler.threading, "Thread", Thread)
    monkeypatch.setattr(cascade_scheduler, "_scheduler_started", False)
    settings_store.put("cascade_auto_enabled", enabled)
    if owner:
        monkeypatch.setenv("SPOTIFY_OWNER_ID", owner)
    real_start_scheduler(lambda sp: None)
    assert started == ([True] if owner else [])
