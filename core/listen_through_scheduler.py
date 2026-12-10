from __future__ import annotations

import logging
import threading
import time

from spotify.spotify_client import get_authenticated_client
import listen_through.run as run_module

logger = logging.getLogger(__name__)

# Keeps a started listen-through's up next playlist current: once an hour,
# sync the scrobbles, take out what's been heard or skipped and top it back
# up. Opening the Listen Through page also updates it (see
# run.update_in_background), and an hourly run that finds one has just
# happened waits for the next hour. Does nothing until one is started.
UPDATE_EVERY_SECONDS = 3600
CHECK_INTERVAL_SECONDS = 300

_scheduler_lock = threading.Lock()
_scheduler_started = False
_warned_logged_out = False


def _maybe_run() -> None:
    global _warned_logged_out
    run = run_module.load()
    if run is None:
        return
    if run.get("updated_at") and time.time() - run["updated_at"] < UPDATE_EVERY_SECONDS:
        return
    sp = get_authenticated_client(long_running=True)
    if sp is None:
        if not _warned_logged_out:
            logger.warning("listen through: no authenticated client, will retry once logged in")
            _warned_logged_out = True
        return
    _warned_logged_out = False
    run_module.update(sp)


def _scheduler_loop() -> None:
    logger.info("listen through: scheduler thread started (up next updated hourly)")
    while True:
        try:
            _maybe_run()
        except Exception:
            logger.exception("listen through: scheduler iteration failed")
        time.sleep(CHECK_INTERVAL_SECONDS)


def start_scheduler() -> None:
    """Starts the daemon scheduler thread once. Safe to call more than once."""
    global _scheduler_started
    with _scheduler_lock:
        if _scheduler_started:
            return
        _scheduler_started = True
    threading.Thread(target=_scheduler_loop, daemon=True).start()
