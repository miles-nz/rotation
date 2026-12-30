from __future__ import annotations

import datetime
import hashlib
import json
import logging
import os
import ssl
import threading
import time
import urllib.request
from typing import Callable
from urllib.parse import urlsplit

import certifi
from spotipy import Spotify

from core.paths import DATA_DIR
import core.job_failures as job_failures
import core.settings_store as settings_store
from core.cancellation import CancelCheck
from spotify.spotify_client import get_authenticated_client
import playlists.cascade as cascade_module

logger = logging.getLogger(__name__)

PENDING_REVIEW_PATH = DATA_DIR / "cascade_pending_review.json"
LAST_RUN_PATH = DATA_DIR / "cascade_last_run.json"
LAST_NOTIFIED_SIGNATURE_PATH = DATA_DIR / "cascade_last_notified_signature.json"
CHECK_INTERVAL_SECONDS = 300
DEFAULT_AUTO_HOUR = 8

# datetime.weekday(): Monday=0 ... Sunday=6 - keep this tuple in that order
# so _DAY_KEYS.index(key) lines up with it directly.
_DAY_KEYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")

_scheduler_lock = threading.Lock()
_scheduler_started = False


# Each setting below is read from settings.json (set on the app's Settings
# page) first, falling back to its env var if it was never set there.


def _auto_enabled() -> bool:
    return settings_store.get(
        "cascade_auto_enabled",
        lambda: os.environ.get("CASCADE_AUTO_ENABLED", "").strip().lower() in {"1", "true", "yes"},
    )


def _configured_hour() -> int:
    stored = settings_store.get("cascade_auto_hour")
    try:
        hour = int(stored if stored is not None else os.environ.get("CASCADE_AUTO_HOUR", str(DEFAULT_AUTO_HOUR)))
    except ValueError:
        hour = DEFAULT_AUTO_HOUR
    return max(0, min(23, hour))


def _configured_schedule() -> dict[int, int]:
    """Parses CASCADE_AUTO_SCHEDULE, e.g. {"mon": 9, "wed": 14, "fri": 18},
    into {weekday_int: hour_utc}. Days not listed don't run at all. Returns
    {} if unset/invalid, meaning "fall back to CASCADE_AUTO_HOUR every day"
    (see _target_hour_for)."""
    parsed = settings_store.get("cascade_auto_schedule")
    if parsed is None:
        raw = os.environ.get("CASCADE_AUTO_SCHEDULE", "").strip()
        if not raw:
            return {}
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            logger.warning("cascade auto-scan: invalid JSON in CASCADE_AUTO_SCHEDULE, ignoring")
            return {}
    return _parse_schedule(parsed)


def _parse_schedule(parsed) -> dict[int, int]:
    if not isinstance(parsed, dict):
        logger.warning("cascade auto-scan: CASCADE_AUTO_SCHEDULE must be a JSON object, ignoring")
        return {}

    schedule: dict[int, int] = {}
    for day_key, hour in parsed.items():
        normalized = str(day_key).strip().lower()[:3]
        if normalized not in _DAY_KEYS:
            logger.warning("cascade auto-scan: unknown day %r in CASCADE_AUTO_SCHEDULE, ignoring", day_key)
            continue
        try:
            schedule[_DAY_KEYS.index(normalized)] = max(0, min(23, int(hour)))
        except (TypeError, ValueError):
            logger.warning("cascade auto-scan: invalid hour %r for day %r in CASCADE_AUTO_SCHEDULE, ignoring", hour, day_key)
    return schedule


def _target_hour_for(weekday: int) -> int | None:
    """Returns the UTC hour the scan should run at for this weekday
    (Monday=0..Sunday=6), or None if today isn't a scheduled day at all.
    CASCADE_AUTO_SCHEDULE takes priority when set; otherwise every day runs
    at CASCADE_AUTO_HOUR, matching the original single-hour behavior."""
    schedule = _configured_schedule()
    if schedule:
        return schedule.get(weekday)
    return _configured_hour()


def env_settings() -> dict:
    """The auto-scan settings that are set via env vars (only those
    actually set, and valid), in settings.json's shape - for the one-time
    copy into it at startup."""
    out: dict = {}
    enabled = os.environ.get("CASCADE_AUTO_ENABLED", "").strip()
    if enabled:
        out["cascade_auto_enabled"] = enabled.lower() in {"1", "true", "yes"}
    hour = os.environ.get("CASCADE_AUTO_HOUR", "").strip()
    if hour:
        try:
            out["cascade_auto_hour"] = max(0, min(23, int(hour)))
        except ValueError:
            pass
    raw_schedule = os.environ.get("CASCADE_AUTO_SCHEDULE", "").strip()
    if raw_schedule:
        try:
            schedule = _parse_schedule(json.loads(raw_schedule))
        except json.JSONDecodeError:
            schedule = {}
        if schedule:
            out["cascade_auto_schedule"] = {_DAY_KEYS[d]: h for d, h in schedule.items()}
    return out


def schedule_settings() -> dict:
    """The auto-scan settings currently in effect, for the Settings page.
    schedule is {"mon": 9, ...} - empty means every day at hour."""
    return {
        "enabled": _auto_enabled(),
        "hour": _configured_hour(),
        "schedule": {_DAY_KEYS[d]: h for d, h in _configured_schedule().items()},
        "days": _DAY_KEYS,
    }


def _webhook_url() -> str:
    return os.environ.get("CASCADE_WEBHOOK_URL", "").strip()


def _base_url() -> str | None:
    """Derives the app's own base URL (http://127.0.0.1:8888 locally, or
    the Railway domain in production) from SPOTIFY_REDIRECT_URI, which is
    already required to be correct for Spotify OAuth to work at all - so
    there's no separate env var to keep in sync."""
    redirect_uri = os.environ.get("SPOTIFY_REDIRECT_URI", "").strip()
    if not redirect_uri:
        return None
    parts = urlsplit(redirect_uri)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}"


def _read_last_run_date() -> str | None:
    if not LAST_RUN_PATH.exists():
        return None
    try:
        return json.loads(LAST_RUN_PATH.read_text()).get("date")
    except (json.JSONDecodeError, OSError):
        return None


def _mark_ran_today() -> None:
    today = datetime.datetime.now(datetime.timezone.utc).date().isoformat()
    LAST_RUN_PATH.write_text(json.dumps({"date": today}))


def load_pending_review() -> dict | None:
    if not PENDING_REVIEW_PATH.exists():
        return None
    try:
        return json.loads(PENDING_REVIEW_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def clear_pending_review() -> None:
    """Called once a pending review has actually been walked through
    (see /cascade/done). Also resets the notified-signature tracking, so a
    future find - even if its content happens to match what was already
    reviewed - is treated as fresh and notifies again."""
    PENDING_REVIEW_PATH.unlink(missing_ok=True)
    LAST_NOTIFIED_SIGNATURE_PATH.unlink(missing_ok=True)


def _read_last_notified_signature() -> str | None:
    if not LAST_NOTIFIED_SIGNATURE_PATH.exists():
        return None
    try:
        return json.loads(LAST_NOTIFIED_SIGNATURE_PATH.read_text()).get("signature")
    except (json.JSONDecodeError, OSError):
        return None


def _write_last_notified_signature(signature: str) -> None:
    LAST_NOTIFIED_SIGNATURE_PATH.write_text(json.dumps({"signature": signature}))


def _write_pending_review(steps: list[dict], summaries: list[dict]) -> None:
    PENDING_REVIEW_PATH.write_text(json.dumps({
        "steps": steps,
        "summaries": summaries,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }))


# Converts _default_cascade_steps()'s UI-prefill shape (camelCase field
# names matching each tool's own DEFAULT_* env var, used by the JS builder
# in templates/cascade.html to pre-fill a step card) into the real `steps`
# shape CascadeRun/scan_step expect - mirroring each step type's
# cascadeGetConfig() in templates/cascade.html exactly.

def _canonicalize_step(ui_step: dict) -> dict | None:
    step_type = ui_step["type"]
    if step_type == "duplicates":
        playlists = ui_step.get("playlists") or []
        if len(playlists) < 2:
            return None
        return {"type": "duplicates", "playlist_ids": [p["id"] for p in playlists]}
    if step_type == "playlist_filter":
        sources = ui_step.get("sources") or []
        if not sources:
            return None
        dest_mode = ui_step.get("destMode")
        if dest_mode not in {"new", "this_year"}:
            dest_mode = "existing"
        if dest_mode == "existing" and not ui_step.get("destPlaylistId"):
            return None
        if dest_mode == "new" and not ui_step.get("destNewName"):
            return None
        return {
            "type": "playlist_filter",
            "playlist_ids": [s["id"] for s in sources],
            "criteria": ui_step.get("criteria") or [],
            "destination_mode": dest_mode,
            "destination_playlist_id": ui_step.get("destPlaylistId"),
            "destination_playlist_name": ui_step.get("destPlaylistName"),
            "destination_name": ui_step.get("destNewName"),
        }
    if step_type == "playlist_cleanup":
        if not ui_step.get("playlistId"):
            return None
        return {
            "type": "playlist_cleanup",
            "playlist_id": ui_step["playlistId"],
            "field": ui_step.get("field"),
            "operator": ui_step.get("operator"),
            "value": ui_step.get("value"),
            "value2": ui_step.get("value2"),
        }
    if step_type == "playlist_diff":
        sources, targets = ui_step.get("sources") or [], ui_step.get("targets") or []
        if not sources or not targets:
            return None
        return {
            "type": "playlist_diff",
            "source_ids": [s["id"] for s in sources],
            "target_ids": [t["id"] for t in targets],
        }
    if step_type == "sync":
        if not ui_step.get("id1") or not ui_step.get("id2"):
            return None
        return {"type": "sync", "playlist_id_1": ui_step["id1"], "playlist_id_2": ui_step["id2"]}
    logger.warning("cascade auto-scan: unknown step type %r in default cascade, skipping", step_type)
    return None


def canonicalize_default_cascade(ui_steps: list[dict]) -> list[dict]:
    return [s for s in (_canonicalize_step(step) for step in ui_steps) if s is not None]


def _summarize_step(step: dict, result) -> dict:
    """Turns one scan_step() result into a JSON-safe, human-readable
    summary. count is the number of reviewable items (0 = nothing here)."""
    step_type = step["type"]
    label = cascade_module.STEP_LABELS[step_type]

    if step_type == "duplicates":
        count = len(result)
        detail = f"{count} duplicate track(s)"
    elif step_type == "playlist_filter":
        count = len(result["matches"])
        dest = (
            result["destination_name"]
            if result["destination_mode"] == "new"
            else result["destination_playlist_name"]
        )
        detail = f'{count} matching track(s) for "{dest}"'
    elif step_type == "playlist_cleanup":
        count = len(result["removals"])
        detail = f'{count} track(s) to remove from "{result["playlist_name"]}"'
    elif step_type == "playlist_diff":
        count = len(result["missing"])
        detail = f"{count} missing track(s)"
    elif step_type == "sync":
        count = len(result["to_add"]) + len(result["to_remove"])
        detail = f"{len(result['to_add'])} to add, {len(result['to_remove'])} to remove"
    else:
        raise ValueError(f"unknown step type {step_type!r}")

    return {"type": step_type, "label": label, "count": count, "detail": detail}


def _result_item_uris(step: dict, result) -> list[str]:
    """Returns the track URIs a scan_step() result would let you act on -
    used to tell whether a later scan found genuinely different content,
    not just the same items turning up again (see _run_signature)."""
    step_type = step["type"]
    if step_type == "duplicates":
        return [r["uri"] for d in result for r in d["releases"]]
    if step_type == "playlist_filter":
        return [m["uri"] for m in result["matches"]]
    if step_type == "playlist_cleanup":
        return [r["uri"] for r in result["removals"]]
    if step_type == "playlist_diff":
        return [t["uri"] for t in result["missing"]]
    if step_type == "sync":
        return [f"+{u}" for u in result["to_add"]] + [f"-{u}" for u in result["to_remove"]]
    raise ValueError(f"unknown step type {step_type!r}")


def _run_signature(steps: list[dict], results: list) -> str:
    """A hash of every reviewable item across all steps, prefixed by step
    index/type so the same URI in two different steps doesn't collide.
    Two runs with the same signature found exactly the same content."""
    parts = [
        f"{i}:{step['type']}:{uri}"
        for i, (step, result) in enumerate(zip(steps, results))
        for uri in _result_item_uris(step, result)
    ]
    parts.sort()
    return hashlib.sha256("\n".join(parts).encode("utf-8")).hexdigest()


_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


def _post_webhook(url: str, text: str) -> None:
    payload = {"content": text} if "discord.com" in url else {"text": text}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        # Discord/Slack sit behind bot-detection (Cloudflare) that 403s
        # requests carrying urllib's default "Python-urllib/x.y" User-Agent.
        headers={"Content-Type": "application/json", "User-Agent": "Rotation-CascadeScheduler/1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10, context=_SSL_CONTEXT) as resp:
            resp.read()
    except Exception:
        logger.exception("cascade auto-scan: failed to post webhook notification")


def _notify_pending_review(summaries: list[dict]) -> None:
    url = _webhook_url()
    if not url:
        return
    lines = [f"- {s['label']}: {s['detail']}" for s in summaries if s["count"] > 0]
    text = "rotation: daily cascade scan found items to review.\n" + "\n".join(lines)
    base_url = _base_url()
    if base_url:
        text += f"\n\n{base_url}/"
    _post_webhook(url, text)


def _notify_reauth_needed() -> None:
    url = _webhook_url()
    if not url:
        return
    text = (
        "rotation: daily cascade scan couldn't run - your Spotify login "
        "has expired. Open the app and log in again."
    )
    base_url = _base_url()
    if base_url:
        text += f"\n\n{base_url}/login"
    _post_webhook(url, text)


def run_daily_scan(default_steps_fn: Callable[[Spotify], list[dict] | None]) -> None:
    """The scheduled scan. A failure is kept for the notifications, and not
    tried again until the next scheduled day."""
    sp = get_authenticated_client(long_running=True)
    if sp is None:
        logger.warning("cascade auto-scan: no authenticated client, skipping")
        _notify_reauth_needed()
        job_failures.record(job_failures.CASCADE_SCAN)
    else:
        try:
            scan(sp, default_steps_fn)
        except Exception:
            logger.exception("cascade auto-scan: scan failed")
            job_failures.record(job_failures.CASCADE_SCAN)
    _mark_ran_today()


def scan(
    sp: Spotify,
    default_steps_fn: Callable[[Spotify], list[dict] | None],
    cancel_check: CancelCheck | None = None,
) -> None:
    """default_steps_fn is app._default_cascade_steps, injected here to
    avoid a circular import. Scan-only - never calls apply_step/apply_current,
    so this can never change a real playlist on its own."""
    ui_steps = default_steps_fn(sp)
    steps = canonicalize_default_cascade(ui_steps) if ui_steps else []
    if not steps:
        logger.info("cascade auto-scan: no default cascade configured, skipping")
        job_failures.clear(job_failures.CASCADE_SCAN)
        return

    run = cascade_module.CascadeRun(steps)
    run.prefetch(sp, cancel_check)
    results = [cascade_module.scan_step(run.cache, step) for step in run.steps]
    summaries = [_summarize_step(step, result) for step, result in zip(run.steps, results)]
    job_failures.clear(job_failures.CASCADE_SCAN)

    if not any(s["count"] > 0 for s in summaries):
        logger.info("cascade auto-scan: nothing to review")
        clear_pending_review()  # whatever an earlier scan found is gone
        return

    # Always refresh the pending-review file/banner with the latest scan,
    # but only send a notification if the actual reviewable items differ
    # from what was last notified - otherwise you'd get pinged again every
    # scheduled run for the same unreviewed stuff.
    # Saved as configured, not run.steps: the review works out "this year's
    # playlist" again when it's opened.
    _write_pending_review(steps, summaries)
    signature = _run_signature(steps, results)
    if signature == _read_last_notified_signature():
        logger.info("cascade auto-scan: same items as last notification, skipping notify")
        return

    _notify_pending_review(summaries)
    _write_last_notified_signature(signature)
    logger.info("cascade auto-scan: found items to review")


def _maybe_run(default_steps_fn) -> None:
    if not _auto_enabled():
        return
    now = datetime.datetime.now(datetime.timezone.utc)
    target_hour = _target_hour_for(now.weekday())
    if target_hour is None:
        return  # not a scheduled day
    if now.hour < target_hour:
        return
    if _read_last_run_date() == now.date().isoformat():
        return
    run_daily_scan(default_steps_fn)


def _scheduler_loop(default_steps_fn) -> None:
    if not _auto_enabled():
        logger.info("cascade auto-scan: turned off in Settings")
    schedule = _configured_schedule()
    if schedule:
        described = ", ".join(f"{_DAY_KEYS[d]}={h}:00" for d, h in sorted(schedule.items()))
        logger.info("cascade auto-scan: scheduler thread started (schedule: %s UTC)", described)
    else:
        logger.info("cascade auto-scan: scheduler thread started (hour=%d UTC, every day)", _configured_hour())
    while True:
        try:
            _maybe_run(default_steps_fn)
        except Exception:
            logger.exception("cascade auto-scan: scheduler iteration failed")
        time.sleep(CHECK_INTERVAL_SECONDS)


def start_scheduler(default_steps_fn: Callable[[Spotify], list[dict] | None]) -> None:
    """Starts the daemon scheduler thread once, only if SPOTIFY_OWNER_ID is
    set. It runs even while the scan is off, so that turning it on in Settings
    takes effect without a restart. Safe to call more than once - only the
    first call actually starts the thread."""
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        if not os.environ.get("SPOTIFY_OWNER_ID"):
            logger.warning("cascade auto-scan: SPOTIFY_OWNER_ID not set, refusing to start")
            return
        _scheduler_started = True
    threading.Thread(target=_scheduler_loop, args=(default_steps_fn,), daemon=True).start()
