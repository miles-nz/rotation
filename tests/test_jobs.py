"""What happens when a tool is asked for something while it's still busy."""

from __future__ import annotations

import threading
import time

import pytest

import app as app_module
import playlists.snapshots as snapshots


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(app_module, "SPOTIFY_OWNER_ID", "owner")
    monkeypatch.setattr(app_module, "_credentials_configured", lambda: True)
    monkeypatch.setattr(app_module, "get_authenticated_client", lambda *args, **kwargs: object())
    monkeypatch.setattr(app_module, "_cascade_run", None)
    client = app_module.app.test_client()
    with client.session_transaction() as session:
        session["user_id"] = "owner"
    return client


def wait_for(job) -> None:
    deadline = time.monotonic() + 5
    while job.status()["status"] in ("running", "cancelling"):
        assert time.monotonic() < deadline, "the job never finished"
        time.sleep(0.005)


@pytest.fixture
def gate():
    """Holds jobs that wait for it, until it's set."""
    gate = threading.Event()
    yield gate
    gate.set()
    for job in app_module._JOBS.values():
        wait_for(job)


@pytest.fixture
def slow_scan(monkeypatch, gate):
    """Duplicate scans that wait for the gate, and give the playlists they read."""

    def run(playlist_ids):
        def target(cancel_check):
            gate.wait(5)
            return playlist_ids

        return target

    monkeypatch.setattr(app_module, "_run_duplicate_scan", run)


FIRST = "/duplicates/scan?playlist_id=a&playlist_id=b"
SECOND = "/duplicates/scan?playlist_id=c&playlist_id=d"


def test_a_second_scan_is_refused(client, slow_scan, gate):
    assert client.get(FIRST).status_code == 200
    refused = client.get(SECOND)
    html = refused.get_data(as_text=True)
    assert refused.status_code == 409
    assert "Already busy" in html
    assert 'href="/jobs/dup"' in html
    assert 'href="/duplicates"' in html

    watching = client.get("/jobs/dup").get_data(as_text=True)
    assert "/duplicates/scan/result" in watching
    gate.set()
    wait_for(app_module._dup_job)
    assert app_module._dup_job.result == ["a", "b"]
    assert client.get(SECOND).status_code == 200


def test_reloading_the_page_keeps_following_the_scan(client, slow_scan):
    client.get(FIRST)
    again = client.get(FIRST)
    assert again.status_code == 200
    assert "/jobs/dup/status" in again.get_data(as_text=True)


def test_the_same_scan_is_refused_while_it_is_being_cancelled(client, slow_scan):
    client.get(FIRST)
    client.post("/jobs/dup/cancel")
    assert client.get(FIRST).status_code == 409


def test_a_rollback_is_refused_while_snapshots_are_being_taken(client, gate, monkeypatch):
    rolled_back = []
    monkeypatch.setattr(snapshots, "take_snapshots", lambda *args: gate.wait(5) and {})
    monkeypatch.setattr(snapshots, "load_snapshot", lambda *args: {})
    monkeypatch.setattr(snapshots, "rollback", lambda *args: rolled_back.append(args))
    client.post("/snapshots/run")
    refused = client.post("/snapshots/playlist/snapshot/rollback", data={"signature": "x"})
    assert refused.status_code == 409
    # The page to watch is for the job that's running, not the one refused.
    assert "/snapshots/run/result" in client.get("/jobs/snapshot").get_data(as_text=True)
    gate.set()
    wait_for(app_module._snapshot_job)
    assert rolled_back == []


def test_a_refused_cascade_leaves_the_first_one_intact(client, gate, monkeypatch):
    fetched = []

    def prefetch(run, sp, cancel_check):
        gate.wait(5)
        fetched.append(run)

    monkeypatch.setattr(app_module.cascade_module.CascadeRun, "prefetch", prefetch)
    steps = '[{"type": "duplicates", "playlist_ids": ["%s", "b"]}]'
    assert client.post("/cascade/start", data={"steps": steps % "a"}).status_code == 200
    assert client.post("/cascade/start", data={"steps": steps % "z"}).status_code == 409
    gate.set()
    wait_for(app_module._cascade_job)
    assert fetched == [app_module._cascade_run]
    assert app_module._cascade_run.steps[0]["playlist_ids"] == ["a", "b"]


@pytest.mark.parametrize("name", ["nothing", "old-songs"])
def test_watching_a_job_that_has_not_run_goes_home(client, name):
    response = client.get(f"/jobs/{name}")
    assert (response.status_code, response.location) == (302, "/")


def test_every_job_has_a_status_and_can_be_cancelled(client):
    for name in app_module._JOBS:
        assert client.get(f"/jobs/{name}/status").json["status"] in ("idle", "done", "cancelled", "error"), name
        assert client.post(f"/jobs/{name}/cancel").json == {"ok": True}, name


def test_an_unknown_job_has_neither(client):
    assert client.get("/jobs/nothing/status").status_code == 404
    assert client.post("/jobs/nothing/cancel").status_code == 404


# --- Logging in -------------------------------------------------------------------


@pytest.mark.parametrize("state", ["?state=%C3%A9", "?state=wrong", ""])
def test_a_login_link_with_the_wrong_state_is_refused(client, state):
    with client.session_transaction() as session:
        session["oauth_state"] = "right"
    response = client.get(f"/callback{state}")
    assert response.status_code == 400
    assert "login link expired" in response.get_data(as_text=True)


def test_a_login_link_with_the_right_state_is_accepted(client):
    with client.session_transaction() as session:
        session["oauth_state"] = "right"
    # No code, as when you press Cancel on Spotify's page.
    assert client.get("/callback?state=right").status_code == 302
