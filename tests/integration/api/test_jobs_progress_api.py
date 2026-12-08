"""Live job progress over the REST API: the tree on job reads, the SSE
payload, and a lab job's trials so far (docs/design/live-progress.md, 5)."""

from __future__ import annotations

import json
import threading
import time
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.services import Services
from stonks.core.progress import step
from tests.integration.app.conftest import AUTH, REMOTE
from tests.integration.auth.helpers import add_user, make_service, session_principal


def _wait_job(client: TestClient, job_id: str, timeout: float = 120) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=AUTH).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _sse(client: TestClient, url: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    name = "message"
    with client.stream("GET", url) as resp:
        assert resp.status_code == 200, resp.read()
        for line in resp.iter_lines():
            if line.startswith("event:"):
                name = line[len("event:") :].strip()
            elif line.startswith("data:"):
                events.append((name, json.loads(line[len("data:") :])))
    return events


#: Seconds a blocked job is held at most while its event stream is read, so
#: a broken test fails instead of hanging. ``TestClient`` hands back a stream
#: only once the app has finished it, so the client cannot release the job
#: when it sees an event; ``_release_when_sent`` does that on the server side.
SSE_SAFETY_SECONDS = 30.0


def _release_when_sent(monkeypatch, release: threading.Event, name: str, wanted) -> None:
    """Release the blocked job once the stream builds an event ``wanted`` accepts.

    Wraps ``_event`` or ``_beat`` in the jobs router. The event is already
    built when the job is let go, so the stream still sends it, and the
    release no longer depends on how fast a busy runner starts the stream.
    """
    from stonks.api.routers import jobs as jobs_router

    real = getattr(jobs_router, name)

    def spy(*args, **kwargs):
        event = real(*args, **kwargs)
        if wanted(event):
            release.set()
        return event

    monkeypatch.setattr(jobs_router, name, spy)


def _lab_body(**extra) -> dict:
    body = {
        "strategy": {"class_path": "stonks.strategies.examples.momentum:Momentum"},
        "universe": ["UP.US", "DOWN.US"],
        "start": "2025-10-01",
        "end": "2026-04-01",
        "budget": 3,
        "survival_tests": ["oos"],
    }
    body.update(extra)
    return body


@pytest.fixture
def blocking(app, client):
    """A ``demo`` job kind that reports two steps and holds until released."""
    runner = app.state.services.runner
    runner._writer.interval = 0.02  # type: ignore[attr-defined]
    reached = threading.Event()
    release = threading.Event()

    def handler(params, ctx):
        ctx.root.plan([("load", "Loading data", 1), ("work", "Working", 3)])
        with step("load", "Loading data"):
            pass
        with step("work", "Working", total=4, unit="item") as s:
            s.advance()
            reached.set()
            release.wait(20)
            s.advance()
        return {"ok": True}

    runner.register("demo", handler, cancellable=True)
    yield runner, reached, release
    release.set()


def test_a_running_job_carries_its_tree_and_steps(client, blocking):
    runner, reached, release = blocking
    job = runner.submit("demo", {})
    assert reached.wait(20)
    deadline = time.monotonic() + 20
    body = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()
    while not body["steps"] and time.monotonic() < deadline:
        body = client.get(f"/api/jobs/{job.id}", headers=AUTH).json()
    assert [s["key"] for s in body["steps"]] == ["work"]
    assert body["steps"][0]["done"] == 1 and body["steps"][0]["unit"] == "item"
    tree = body["progress_tree"]
    assert [c["key"] for c in tree["root"]["children"]] == ["load", "work"]
    assert body["cancellable"] is True and body["cancel_requested"] is False
    assert body["server_time"] and body["alive_at"] and body["updated_at"]
    assert body["message"] == "Working: 1 of 4 items"
    listed = client.get("/api/jobs", headers=AUTH).json()["items"]
    row = next(j for j in listed if j["id"] == job.id)
    assert row["progress_tree"] is None
    assert [s["key"] for s in row["steps"]] == ["work"]
    release.set()
    done = _wait_job(client, job.id)
    assert done["progress_tree"]["root"]["status"] == "done"
    assert done["steps"] == [] and done["cancellable"] is False


def test_the_event_stream_carries_the_tree(client, blocking, monkeypatch):
    runner, reached, release = blocking
    job = runner.submit("demo", {})
    assert reached.wait(20)
    # Seen running with its steps: let the job finish.
    _release_when_sent(monkeypatch, release, "_event", lambda e: bool(e.steps))
    safety = threading.Timer(SSE_SAFETY_SECONDS, release.set)
    safety.start()
    try:
        events = _sse(client, f"/api/jobs/{job.id}/events")
    finally:
        safety.cancel()
    name, last = events[-1]
    assert name == "done" and last["status"] == "succeeded"
    assert last["progress_tree"]["root"]["status"] == "done"
    assert last["server_time"] and last["updated_at"]
    live = [data for kind, data in events if kind == "status" and data["steps"]]
    assert live, "no event carried the running steps"
    assert live[0]["steps"][0]["key"] == "work"
    assert "cancel_requested" in live[0] and "eta_seconds" in live[0]


def test_a_heartbeat_alone_sends_a_light_beat_event(app, client, blocking, monkeypatch):
    runner, reached, release = blocking
    runner._writer.beat_seconds = 0.05  # type: ignore[attr-defined]
    job = runner.submit("demo", {})
    assert reached.wait(20)
    _release_when_sent(monkeypatch, release, "_beat", lambda e: True)
    safety = threading.Timer(SSE_SAFETY_SECONDS, release.set)
    safety.start()
    try:
        events = _sse(client, f"/api/jobs/{job.id}/events")
    finally:
        safety.cancel()
    beats = [data for kind, data in events if kind == "beat"]
    assert beats, [kind for kind, _ in events]
    assert beats[0]["alive_at"] and beats[0]["progress_tree"] is None
    assert beats[0]["steps"] == []


# ---- trials so far ----------------------------------------------------------


def test_lab_run_trials_while_and_after(client, app):
    resp = client.post("/api/lab/runs", json=_lab_body(), headers=AUTH)
    assert resp.status_code == 202
    job_id = resp.json()["id"]
    done = _wait_job(client, job_id)
    assert done["status"] == "succeeded", done["error"]
    body = client.get(f"/api/lab/runs/{job_id}/trials", headers=AUTH).json()
    assert body["job_id"] == job_id
    assert body["run_id"] == done["result"]["run_id"]
    assert body["status"] == "succeeded"
    assert body["total_planned"] == 3
    assert [t["trial_index"] for t in body["trials"]] == [0, 1, 2]
    assert all(t["finish_order"] for t in body["trials"])
    assert body["best_index"] in (0, 1, 2)
    # what the trials view shows beside the trials
    assert body["objective"] == "sharpe" and body["objective_label"] == "Sharpe"
    assert [p["name"] for p in body["parameters"]][:1] == ["lookback_days"]
    assert "lookback_days" in body["tuned"]
    assert all(name not in body["tuned"] for name in body["fixed"])
    assert all(isinstance(t["n_trades"], int) for t in body["trials"])


def test_lab_run_trials_before_the_run_is_registered(client, app):
    store = app.state.services.runner.store
    job = store.create("lab_run", {"budget": 7})  # never handed to a worker
    body = client.get(f"/api/lab/runs/{job.id}/trials", headers=AUTH).json()
    assert body == {
        "job_id": job.id,
        "run_id": None,
        "status": "queued",
        "trials": [],
        "total_planned": 7,
        "best_index": None,
        "objective": None,
        "objective_label": None,
        "parameters": [],
        "tuned": [],
        "fixed": {},
        "score_note": None,
    }


def test_lab_run_trials_of_another_kind_or_unknown_is_404(client, app):
    store = app.state.services.runner.store
    other = store.create("backtest", {})
    assert client.get(f"/api/lab/runs/{other.id}/trials", headers=AUTH).status_code == 404
    assert client.get("/api/lab/runs/job_missing/trials", headers=AUTH).status_code == 404


def test_lab_run_trials_declares_read():
    from stonks.api.deps import route_permissions
    from stonks.api.routers import lab
    from stonks.auth import Permission

    perms = {(m, p): perm for m, p, perm in route_permissions(lab.router.routes)}
    assert perms[("GET", "/api/lab/runs/{job_id}/trials")] == Permission.READ


def test_another_users_lab_run_trials_are_404(settings, seeded, fake_source):
    settings.api.allowed_hosts = ["testserver"]
    auth = make_service(
        settings.state.path, legacy="test-token-123", clock=lambda: datetime.now(UTC)
    )
    svc = Services.create(AppContext(settings, source_factory=lambda: fake_source))
    application = create_app(settings, services=svc)
    application.state.auth = auth
    alice = add_user(settings.state.path, "alice@example.com", Role.TRADER)
    bob = add_user(settings.state.path, "bob@example.com", Role.TRADER)

    def headers(uid: str) -> dict[str, str]:
        _, token = auth.create_token(
            session_principal(uid, Role.TRADER), name="t", scopes=["read", "lab"]
        )
        return {"Authorization": f"Bearer {token}"}

    with TestClient(application, client=REMOTE, base_url="https://testserver") as c:
        job = svc.runner.store.create("lab_run", {"budget": 2}, owner_id=alice)
        assert c.get(f"/api/lab/runs/{job.id}/trials", headers=headers(alice)).status_code == 200
        assert c.get(f"/api/lab/runs/{job.id}/trials", headers=headers(bob)).status_code == 404
