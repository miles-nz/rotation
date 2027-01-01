from __future__ import annotations

import contextvars
import logging
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

from core.cancellation import CancelCheck, OperationCancelled

_ACTIVE_STATUSES = {"running", "cancelling"}

# Which run of a job the current thread is working for, if any. Jobs listen to
# the same loggers, so this is how each tells its own messages from the rest.
_current_run: contextvars.ContextVar[object | None] = contextvars.ContextVar("current_run", default=None)


class JobThreadPool(ThreadPoolExecutor):
    """A ThreadPoolExecutor whose threads work for the same job as the code
    that gave them the work. Use it for anything a job might run: messages
    from a plain one's threads don't reach the progress page."""

    def submit(self, fn, /, *args, **kwargs):
        return super().submit(contextvars.copy_context().run, fn, *args, **kwargs)


class BackgroundJob:
    """Runs one operation at a time in a background thread, capturing log
    lines it sends to the given loggers so a frontend can poll progress, with
    cooperative cancellation. Starting a job while one is already active is
    refused, and the caller has to say so.
    """

    def __init__(self, logger_names: list[str]):
        self._lock = threading.Lock()
        self._state: dict[str, Any] = {
            "status": "idle",
            "lines": [],
            "progress": {},
            "error": None,
        }
        self._cancel_event = threading.Event()
        self._run: object | None = None  # the one under way
        self.result: Any = None
        # What the page following the current (or last) run needs to show it.
        self.page: dict | None = None

        handler = self._make_handler()
        for name in logger_names:
            logging.getLogger(name).addHandler(handler)

    def _make_handler(self) -> logging.Handler:
        job = self
        lock = self._lock
        state = self._state

        class _Handler(logging.Handler):
            def emit(self, record: logging.LogRecord) -> None:
                # A record carrying a "progress" extra updates that
                # playlist's entry in place instead of appending a line, so
                # per-page fetch updates render as a moving bar rather than
                # a growing wall of near-identical log lines.
                progress = getattr(record, "progress", None)
                run = _current_run.get()
                with lock:
                    if run is None or run is not job._run:
                        return
                    if progress is not None:
                        state["progress"][progress["id"]] = progress
                    else:
                        state["lines"].append(self.format(record))

        handler = _Handler()
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s", "%H:%M:%S"))
        return handler

    def start(self, target: Callable[[CancelCheck], Any], page: dict | None = None) -> bool:
        """target receives a cancel_check callable and returns the job's
        result. Returns False (and does nothing) if a job is already
        running/cancelling."""
        this_run = object()
        with self._lock:
            if self._state["status"] in _ACTIVE_STATUSES:
                return False
            self._state["status"] = "running"
            self._state["lines"] = []
            self._state["progress"] = {}
            self._state["error"] = None
            self._run = this_run
            self.page = page
        self._cancel_event.clear()
        self.result = None

        def run() -> None:
            _current_run.set(this_run)
            try:
                self.result = target(self._cancel_event.is_set)
                with self._lock:
                    self._run = None
                    self._state["status"] = "done"
            except OperationCancelled:
                with self._lock:
                    self._run = None
                    self._state["status"] = "cancelled"
            except Exception as exc:
                logging.getLogger("background_job").exception("background job failed")
                with self._lock:
                    self._run = None
                    self._state["status"] = "error"
                    self._state["error"] = str(exc)

        threading.Thread(target=run, daemon=True).start()
        return True

    def cancel(self) -> None:
        with self._lock:
            if self._state["status"] == "running":
                self._state["status"] = "cancelling"
        self._cancel_event.set()

    def status(self) -> dict:
        with self._lock:
            state = dict(self._state)
            state["progress"] = dict(state["progress"])
            return state
