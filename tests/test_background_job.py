"""Which messages a job's progress page shows: its own, and no one else's."""

from __future__ import annotations

import ast
import logging
import threading
import time
from pathlib import Path

import pytest

import core.background_job as background_job
from core.background_job import BackgroundJob

REPO = Path(__file__).resolve().parent.parent
logger = logging.getLogger("tests.shared")


@pytest.fixture
def jobs(caplog):
    """Two jobs that listen to the same logger."""
    caplog.set_level(logging.INFO, logger="tests.shared")
    yield BackgroundJob(["tests.shared"]), BackgroundJob(["tests.shared"])
    logger.handlers.clear()


def wait_for(job: BackgroundJob) -> None:
    deadline = time.monotonic() + 5
    while job.status()["status"] in ("running", "cancelling"):
        assert time.monotonic() < deadline, "the job never finished"
        time.sleep(0.002)


def shown(job: BackgroundJob) -> tuple[list[str], list[str]]:
    """(its messages without their times, the names of its progress bars)"""
    status = job.status()
    return [line.split(" ", 1)[1] for line in status["lines"]], list(status["progress"])


def report(name: str) -> None:
    logger.info("message from %s", name)
    logger.info("", extra={"progress": {"id": name, "name": name, "current": 1, "total": 2}})


def test_two_jobs_at_once_each_show_their_own_messages(jobs):
    both_running = threading.Barrier(2)

    def work(name):
        def target(cancel_check):
            both_running.wait(5)
            report(name)
            both_running.wait(5)  # neither finishes before the other has reported

        return target

    for job, name in zip(jobs, ("first", "second")):
        assert job.start(work(name))
    for job, name in zip(jobs, ("first", "second")):
        wait_for(job)
        assert shown(job) == ([f"message from {name}"], [name])


def test_messages_from_outside_any_job_are_left_out(jobs):
    job, _ = jobs
    gate = threading.Event()
    report("before")
    job.start(lambda cancel_check: (gate.wait(5), report("the job")))
    report("a page opened meanwhile")
    gate.set()
    wait_for(job)
    report("after")
    assert shown(job) == (["message from the job"], ["the job"])


def test_messages_from_a_jobs_other_threads_are_shown(jobs):
    job, other = jobs

    def target(cancel_check):
        with background_job.JobThreadPool(max_workers=3) as pool:
            list(pool.map(report, ["a", "b"]))
            pool.submit(report, "c").result()

    job.start(target)
    wait_for(job)
    messages, bars = shown(job)
    assert sorted(messages) == ["message from a", "message from b", "message from c"]
    assert sorted(bars) == ["a", "b", "c"]
    assert shown(other) == ([], [])


def test_a_thread_left_over_from_the_last_run_is_left_out(jobs):
    """Album colours doesn't wait for its downloads when it's cancelled."""
    job, _ = jobs
    gate, late = threading.Event(), []

    def first(cancel_check):
        pool = background_job.JobThreadPool(max_workers=1)
        late.append(pool.submit(lambda: (gate.wait(5), report("the last run"))))
        pool.shutdown(wait=False)

    def second(cancel_check):
        gate.set()
        late[0].result(5)
        report("this run")

    job.start(first)
    wait_for(job)
    job.start(second)
    wait_for(job)
    assert shown(job) == (["message from this run"], ["this run"])


def test_the_app_only_uses_the_pool_that_keeps_messages():
    """A plain ThreadPoolExecutor's messages wouldn't reach the progress page."""
    files = [REPO / "app.py", *(f for package in REPO.glob("*/__init__.py") for f in package.parent.rglob("*.py"))]
    assert len(files) > 20
    users = {
        str(f.relative_to(REPO)) for f in files for node in ast.walk(ast.parse(f.read_text()))
        if isinstance(node, (ast.Name, ast.Attribute)) and "ThreadPoolExecutor" in (getattr(node, "id", ""), getattr(node, "attr", ""))
    }
    assert users == {"core/background_job.py"}
