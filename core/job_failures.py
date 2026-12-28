from __future__ import annotations

import json
import logging
import os
import threading
import time

from core.paths import DATA_DIR

logger = logging.getLogger(__name__)

# The scheduled jobs whose last run failed: {job: unix seconds it failed at}.
# A job is dropped from here by its next successful run, scheduled or not. On
# disk so a restart doesn't hide a failure nobody has seen yet.
FAILURES_PATH = DATA_DIR / "job_failures.json"

SNAPSHOT = "snapshot"
CASCADE_SCAN = "cascade_scan"

_lock = threading.Lock()


def load() -> dict[str, int]:
    if not FAILURES_PATH.exists():
        return {}
    try:
        return json.loads(FAILURES_PATH.read_text())
    except (json.JSONDecodeError, OSError):
        logger.warning("job failures file unreadable", exc_info=True)
        return {}


def _save(failures: dict[str, int]) -> None:
    temp = FAILURES_PATH.with_suffix(".tmp")
    temp.write_text(json.dumps(failures))
    os.replace(temp, FAILURES_PATH)


def record(job: str) -> None:
    with _lock:
        _save({**load(), job: int(time.time())})


def clear(job: str) -> None:
    with _lock:
        failures = load()
        if failures.pop(job, None) is not None:
            _save(failures)
