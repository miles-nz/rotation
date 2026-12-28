from __future__ import annotations

from datetime import datetime

import core.cascade_scheduler as cascade_scheduler
import core.job_failures as job_failures
import core.snapshot_scheduler as snapshot_scheduler
import lastfm.scrobble_fixes as scrobble_fixes

# What needs doing, for the Notifications tab and bell. Worked out afresh from
# what each tool has saved, never stored, so one goes away by itself once it's
# dealt with. Only small local files are read: this runs for every page.


def _timestamp(iso: str | None) -> int | None:
    """Unix seconds of a saved UTC time, which may end in Z."""
    try:
        return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())
    except (AttributeError, ValueError):
        return None


def current(lastfm_ready: bool) -> list[dict]:
    """Every notification, failed jobs first: {"kind", ...} with what
    templates/_notifications.html needs to describe that kind."""
    found = []

    failures = job_failures.load()
    if job_failures.SNAPSHOT in failures:
        found.append({
            "kind": "snapshot_failed",
            "failed_at": failures[job_failures.SNAPSHOT],
            "last_saved_at": _timestamp((snapshot_scheduler.read_last_run() or {}).get("at")),
        })
    if job_failures.CASCADE_SCAN in failures:
        found.append({"kind": "cascade_failed", "failed_at": failures[job_failures.CASCADE_SCAN]})

    review = cascade_scheduler.load_pending_review()
    if review:
        steps = [s for s in review["summaries"] if s["count"]]
        found.append({
            "kind": "cascade_review",
            "count": sum(s["count"] for s in steps),
            "steps": steps,
            "scanned_at": _timestamp(review.get("created_at")),
        })

    fixes = scrobble_fixes.pending_count() if lastfm_ready else 0
    if fixes:
        found.append({"kind": "scrobble_fixes", "count": fixes})
    return found
