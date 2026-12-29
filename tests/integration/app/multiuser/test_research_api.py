"""The AI research loop end to end (roadmap 22.9): the REST routes, a
scripted model, and real lab runs on the seeded lake, each counted in the
trial ledger under the session's family. Nothing is registered."""

from __future__ import annotations

import sqlite3
import time
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.app.errors import ConflictError
from stonks.assistant import guard, research_store
from stonks.assistant.fake import FakeChatModel, Script, call
from stonks.assistant.research import FINISH, PROPOSE
from stonks.lab.parallel import ParallelSettings
from stonks.lab.trials import TrialLedger
from stonks.store.state import SqliteState

BASE_URL = "http://model.local/v1"
CUTOFF = date(2025, 12, 31)
MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
HYPOTHESIS = "Recent winners keep rising for weeks because investors underreact to news."
PREMORTEM = "It is only beta to a rising market."


def _proposal(**over) -> dict:
    args = {
        "hypothesis": HYPOTHESIS,
        "premortem": PREMORTEM,
        "class_path": MOMENTUM,
        "start": "2025-10-01",
        "end": "2026-04-01",
        "budget": 3,
        "train_ratio": 0.5,
    }
    args.update(over)
    return args


@pytest.fixture
def model(app) -> FakeChatModel:
    services = app.state.services
    settings = services.context.settings
    settings.assistant.base_url = BASE_URL
    settings.assistant.research.model_cutoff = CUTOFF
    settings.lab.parallel = ParallelSettings(max_workers=1)
    fake = FakeChatModel()
    services.assistant.model_factory = lambda cfg: fake
    services.assistant.stop()  # no model server: no model slot either
    services.assistant.slot = None
    return fake


def _wait(client, headers, job_id: str, timeout: float = 120) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def _start(client, headers, **over):
    body = {"goal": "find a momentum edge in these names", "universe": ["UP.US", "DOWN.US"]}
    body.update(over)
    return client.post("/api/assistant/research", json=body, headers=headers)


def test_off_without_a_model_endpoint(client, people):
    resp = _start(client, people["alice"]["headers"])
    assert resp.status_code == 503 and resp.json()["code"] == "not_configured"


def test_off_without_the_model_cutoff(client, people, app):
    """Qwen states no training cutoff, so the loop is off for it (Gemma has one)."""
    app.state.services.context.settings.assistant.base_url = BASE_URL
    app.state.services.context.settings.assistant.model = "qwen"
    resp = _start(client, people["alice"]["headers"])
    assert resp.status_code == 503
    assert "model_cutoff" in resp.json()["detail"]


def test_a_viewer_cannot_start_research(client, people, model):
    resp = _start(client, people["vic"]["headers"])
    assert resp.status_code == 403


def test_a_frozen_assistant_starts_no_session(client, people, model, settings):
    with SqliteState(settings.state.path) as state:
        guard.freeze(state, people["alice"]["id"], 60, "a burst", datetime.now(UTC))
    resp = _start(client, people["alice"]["headers"])
    assert resp.status_code == 409


def test_a_session_runs_ledgered_trials_and_registers_nothing(client, people, model, settings):
    alice = people["alice"]
    model.turns = [
        Script(calls=(call(PROPOSE, _proposal()),)),
        # validation would start before the cutoff: rejected, never run
        Script(calls=(call(PROPOSE, _proposal(end="2026-01-20")),)),
        Script(calls=(call(PROPOSE, _proposal(register_strategy=True)),)),
        Script(calls=(call(FINISH, {"summary": "Momentum did not survive."}),)),
    ]
    with SqliteState(settings.state.path) as state:
        strategies_before = state.sql("SELECT COUNT(*) AS n FROM strategies")[0]["n"]

    resp = _start(client, alice["headers"], max_trials=100_000)
    assert resp.status_code == 202, resp.text
    job = _wait(client, alice["headers"], resp.json()["id"])
    assert job["status"] == "succeeded", job["error"]
    session = job["result"]
    assert session["status"] == "done" and session["summary"] == "Momentum did not survive."
    # a request may only lower the configured budget
    assert session["max_trials"] == settings.assistant.research.max_trials

    detail = client.get(f"/api/assistant/research/{session['id']}", headers=alice["headers"])
    assert detail.status_code == 200
    proposals = detail.json()["proposals"]
    assert [p["status"] for p in proposals] == ["done", "rejected", "rejected"]
    assert "cutoff" in proposals[1]["reason"]
    assert "governance" in proposals[2]["reason"]
    ran = proposals[0]
    assert ran["hypothesis"] == HYPOTHESIS and ran["validation_start"] > CUTOFF.isoformat()
    assert ran["outcome"]["n_trials_family"] == 3
    assert detail.json()["trials_used"] == 3

    with SqliteState(settings.state.path) as state:
        ledger = TrialLedger(state, settings.registry.artifacts_dir)
        run = ledger.run(ran["lab_run_id"])
        assert run["family"] == session["id"]
        assert run["hypothesis"] == HYPOTHESIS and run["premortem"] == PREMORTEM
        assert ledger.n_trials_family(session["id"]) == 3
        assert state.sql("SELECT COUNT(*) AS n FROM strategies")[0]["n"] == strategies_before

    listed = client.get("/api/assistant/research", headers=alice["headers"]).json()
    assert [s["id"] for s in listed["items"]] == [session["id"]]
    # another person's session reads as missing
    other = client.get(f"/api/assistant/research/{session['id']}", headers=people["bob"]["headers"])
    assert other.status_code == 404
    assert (
        client.get("/api/assistant/research", headers=people["bob"]["headers"]).json()["total"] == 0
    )


# ---- sessions whose job is over (REQ-LAB-RES-6) ------------------------------------------


def _open_session(services, owner: str, job_status: str | None, **job) -> str:
    """A session left open, with a job row in ``job_status`` (None: no job)."""
    store = services.research._store
    cfg = services.context.settings.assistant
    session = store.create_session(
        owner, "find an edge", model="m", model_cutoff=CUTOFF, budget=cfg.research
    )
    if job_status is not None:
        row = services.runner.store.create(
            "assistant_research", {"session_id": session.id}, owner_id=owner
        )
        store.mark_running(session.id, row.id)
        if job_status not in ("queued", "running"):
            services.runner.store.finish(row.id, job_status, **job)
    return session.id


def _detail(client, headers, sid: str) -> dict:
    return client.get(f"/api/assistant/research/{sid}", headers=headers).json()


def test_a_refused_submit_closes_the_session_with_the_reason(
    client, people, model, app, monkeypatch
):
    def refuse(*_args, **_kw):
        raise ConflictError("job runner is shutting down")

    monkeypatch.setattr(app.state.services.research._runner, "submit", refuse)
    alice = people["alice"]["headers"]
    assert _start(client, alice).status_code == 409
    (session,) = client.get("/api/assistant/research", headers=alice).json()["items"]
    assert session["status"] == "failed" and session["finished_at"]
    assert "shutting down" in session["stop_reason"]


def test_an_unexpected_error_at_the_start_is_told_in_plain_words(
    client, people, model, app, monkeypatch
):
    """The session shows no raw error, and closes later when the state file
    could not take the news at once."""
    research = app.state.services.research

    def refuse(*_args, **_kw):
        raise sqlite3.OperationalError("database is locked")

    alice = people["alice"]["headers"]
    with monkeypatch.context() as patch:
        patch.setattr(research._runner, "submit", refuse)
        with pytest.raises(sqlite3.OperationalError):
            _start(client, alice)
        patch.setattr(research._store, "close_session", refuse)
        with pytest.raises(sqlite3.OperationalError):
            _start(client, alice)
    rows = client.get("/api/assistant/research", headers=alice).json()["items"]
    assert sorted(r["status"] for r in rows) == ["failed", "queued"]
    reason = next(r["stop_reason"] for r in rows if r["status"] == "failed")
    assert "starting the session" in reason and "database" not in reason
    monkeypatch.setattr(research_store, "JOB_GRACE", timedelta(seconds=-5))
    rows = client.get("/api/assistant/research", headers=alice).json()["items"]
    assert [r["status"] for r in rows] == ["failed", "failed"]


def test_a_session_a_crash_left_running_is_closed_and_its_trials_count(client, people, model, app):
    services = app.state.services
    alice = people["alice"]
    sid = _open_session(services, alice["id"], "failed", error="interrupted: the server stopped")
    services.research._store.add_proposal(sid, _proposal(budget=4), status="running", budget=4)
    (listed,) = client.get("/api/assistant/research", headers=alice["headers"]).json()["items"]
    assert listed["status"] == "failed" and "server stopped" in listed["stop_reason"]
    detail = _detail(client, alice["headers"], sid)
    assert detail["finished_at"] and detail["trials_used"] == 4  # REQ-LAB-RES-4
    (proposal,) = detail["proposals"]
    assert proposal["status"] == "failed" and proposal["trials"] == 4


def test_a_session_cancelled_before_it_started_is_stopped(client, people, model, app):
    services = app.state.services
    alice = people["alice"]
    store = services.research._store
    sid = _open_session(services, alice["id"], None)
    row = services.runner.store.create(
        "assistant_research", {"session_id": sid}, owner_id=alice["id"]
    )
    store.set_job(sid, row.id)
    assert _detail(client, alice["headers"], sid)["status"] == "queued"  # its job still waits
    services.runner.store.cancel(row.id)
    detail = _detail(client, alice["headers"], sid)
    assert detail["status"] == "stopped" and "cancelled" in detail["stop_reason"]


def test_a_session_without_a_job_is_closed_once_none_can_be_on_the_way(
    client, people, model, app, settings
):
    services = app.state.services
    alice = people["alice"]
    sid = _open_session(services, alice["id"], None)
    # just created: its job may be on the way
    assert _detail(client, alice["headers"], sid)["status"] == "queued"
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE research_sessions SET created_at = ? WHERE id = ?",
            ["2026-01-01T00:00:00+00:00", sid],
        )
    detail = _detail(client, alice["headers"], sid)
    assert detail["status"] == "failed" and detail["stop_reason"]


def test_a_session_whose_job_runs_or_is_done_is_left_alone(client, people, model, app):
    services = app.state.services
    alice = people["alice"]
    running = _open_session(services, alice["id"], "running")
    done = _open_session(services, alice["id"], "succeeded")
    services.research._store.finish_session(done, "done", summary="Nothing survived.")
    before = services.research._store.session(done)
    assert _detail(client, alice["headers"], running)["status"] == "running"
    assert _detail(client, alice["headers"], done)["summary"] == "Nothing survived."
    assert services.research._store.session(done) == before


# ---- the lockbox (REQ-LAB-DATA-12) -------------------------------------------------------


@pytest.mark.lockbox
def test_a_cutoff_inside_the_lockbox_starts_no_session(client, people, model):
    """The cutoff (2025-12-31) is inside the last 12 months, so no
    validation window fits before the lockbox: refused in words."""
    resp = _start(client, people["alice"]["headers"])
    assert resp.status_code == 503 and resp.json()["code"] == "not_configured"
    assert "lockbox" in resp.json()["detail"]
    assert (
        client.get("/api/assistant/research", headers=people["alice"]["headers"]).json()["total"]
        == 0
    )


@pytest.mark.lockbox
def test_a_research_window_into_the_lockbox_is_rejected_and_never_opens_it(
    client, people, model, settings, app
):
    services = app.state.services
    services.context.settings.assistant.research.model_cutoff = date(2023, 6, 30)
    lockbox = services.lab.lockbox.start()
    assert lockbox is not None
    alice = people["alice"]
    model.turns = [
        Script(calls=(call(PROPOSE, _proposal(start="2023-01-01", end=lockbox.isoformat())),)),
        Script(calls=(call(FINISH, {"summary": "Nothing ran."}),)),
    ]
    resp = _start(client, alice["headers"])
    assert resp.status_code == 202, resp.text
    job = _wait(client, alice["headers"], resp.json()["id"])
    assert job["status"] == "succeeded", job["error"]
    detail = client.get(
        f"/api/assistant/research/{job['result']['id']}", headers=alice["headers"]
    ).json()
    (proposal,) = detail["proposals"]
    assert proposal["status"] == "rejected" and proposal["lab_run_id"] is None
    assert f"inside the lockbox that starts {lockbox}" in proposal["reason"]
    assert detail["trials_used"] == 0
    system = model.requests[0][0][0].content
    assert f"The lockbox starts {lockbox}" in system
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM lab_lockbox_openings")[0]["n"] == 0
