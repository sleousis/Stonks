"""A lab worker on another machine (roadmap 14.9): the queue, the lake
snapshot and the results go through ``/api/lab/worker/*`` with a
``lab_worker`` token. FastAPI's TestClient plays the remote API, so the
worker below never opens the server's state DB or lake."""

from __future__ import annotations

import base64
import threading
from datetime import UTC, date, datetime

import pytest
from fastapi.testclient import TestClient

from stonks.accounts import Role
from stonks.api import create_app
from stonks.app.context import AppContext
from stonks.app.jobs import JobContext
from stonks.app.lab import LabRunRequest
from stonks.app.services import Services
from stonks.app.strategies import StrategyRef
from stonks.app.sweep import SweepRequest
from stonks.config import LakeConfig, RegistryConfig, StateConfig
from stonks.lab.offload.queue import LabQueue
from stonks.lab.offload.remote_worker import build_remote_worker
from stonks.lab.offload.settings import LabOffloadSettings
from stonks.lab.parallel import ParallelSettings
from stonks.security import KeyRing, SecretBox, generate_key
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user, make_service, session_principal

BASE = "https://testserver"
REMOTE_PEER = ("203.0.113.7", 50000)


def _request(**overrides) -> LabRunRequest:
    base = {
        "strategy": StrategyRef(class_path="stonks.strategies.examples.momentum:Momentum"),
        "universe": ["UP.US", "DOWN.US"],
        "start": date(2025, 10, 1),
        "end": date(2026, 4, 1),
        "tuner": "random",
        "budget": 2,
        "survival_tests": ["oos"],
        "hypothesis": "Winners keep winning for months",  # REQ-LAB-RUN-12
        "premortem": "Chop",
    }
    base.update(overrides)
    return LabRunRequest(**base)


@pytest.fixture
def offload_settings(settings):
    settings.api.allowed_hosts = ["testserver"]
    settings.lab = settings.lab.model_copy(
        update={
            "parallel": ParallelSettings(max_workers=1),
            "offload": LabOffloadSettings(
                executor="worker", heartbeat_seconds=0.05, poll_seconds=0.05
            ),
        }
    )
    return settings


@pytest.fixture
def auth(settings, seeded):
    box = SecretBox(KeyRing.parse(f"k1:{generate_key()}"))
    return make_service(
        settings.state.path, legacy="test-token-123", box=box, clock=lambda: datetime.now(UTC)
    )


@pytest.fixture
def app(offload_settings, seeded, fake_source, auth):
    svc = Services.create(AppContext(offload_settings, source_factory=lambda: fake_source))
    application = create_app(offload_settings, services=svc)
    application.state.auth = auth
    return application


@pytest.fixture
def api(app) -> Services:
    return app.state.services


@pytest.fixture
def http(app):
    with TestClient(app, client=REMOTE_PEER, base_url=BASE) as c:
        yield c


def _token(auth, settings, email: str, role: Role, scopes: list[str]) -> str:
    uid = add_user(settings.state.path, email, role)
    _, token = auth.create_token(session_principal(uid, role), name="t", scopes=scopes)
    return token


@pytest.fixture
def worker_token(auth, settings) -> str:
    return _token(auth, settings, "worker@example.com", Role.ADMIN, ["lab_worker"])


@pytest.fixture
def remote(offload_settings, http, worker_token, tmp_path):
    """The worker's own install: another data folder, nothing shared."""
    home = tmp_path / "pc"
    own = offload_settings.model_copy(
        update={
            "lake": LakeConfig(path=home / "lake.duckdb"),
            "state": StateConfig(path=home / "state.sqlite"),
            "registry": RegistryConfig(artifacts_dir=home / "artifacts"),
        }
    )
    return build_remote_worker(
        own, api_url=BASE, token=worker_token, worker_id="w-remote", http=http
    )


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


# ---- permissions -------------------------------------------------------------------


def test_a_worker_token_reaches_the_worker_routes_and_nothing_else(http, worker_token):
    headers = _auth(worker_token)
    claim = http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=headers)
    assert claim.status_code == 200 and claim.json() == {"job": None}
    assert http.get("/api/strategies", headers=headers).status_code == 403
    assert http.get("/api/jobs", headers=headers).status_code == 403
    run = http.post("/api/lab/runs", json=_request().model_dump(mode="json"), headers=headers)
    assert run.status_code == 403


def test_a_worker_token_cannot_read_the_auth_routes_either(http, worker_token):
    # "nothing else, not even reads" (docs/security.md): the /api/auth routes
    # sit behind require_token, not authorize, and must confine it too.
    from stonks.auth.credentials import parse_api_token

    headers = _auth(worker_token)
    for path in ("/api/auth/me", "/api/auth/tokens", "/api/auth/toolsets", "/api/auth/check"):
        assert http.get(path, headers=headers).status_code == 403, path
    # revoking itself stays possible: tokens.revoke is granted to every scope
    token_id = parse_api_token(worker_token)
    assert http.delete(f"/api/auth/tokens/{token_id}", headers=headers).status_code == 204
    claim = http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=headers)
    assert claim.status_code == 401


@pytest.mark.parametrize(
    ("role", "scopes"),
    [(Role.TRADER, ["read", "trade", "lab"]), (Role.ADMIN, ["read", "trade", "lab", "admin"])],
)
def test_other_tokens_cannot_act_as_a_worker(http, auth, settings, role, scopes):
    token = _token(auth, settings, f"{role.value}@example.com", role, scopes)
    for path, body in [
        ("/api/lab/worker/register", {"worker_id": "w1", "host": "pc", "pid": 1, "cpus": 2}),
        ("/api/lab/worker/claim", {"worker_id": "w1"}),
        ("/api/lab/worker/stop", {"worker_id": "w1"}),
    ]:
        assert http.post(path, json=body, headers=_auth(token)).status_code == 403, path
    snap = http.get("/api/lab/worker/snapshots/20260101T000000000000Z", headers=_auth(token))
    assert snap.status_code == 403
    assert http.post("/api/lab/worker/claim", json={"worker_id": "w1"}).status_code == 401


def test_a_worker_token_of_a_demoted_admin_reads_nothing(http, auth, settings):
    # Demoting the admin clamps the lab_worker scope away. The token is then
    # left with no scope at all, and must not fall back to plain reads.
    uid = add_user(settings.state.path, "was-admin@example.com", Role.ADMIN)
    _, token = auth.create_token(
        session_principal(uid, Role.ADMIN), name="w", scopes=["lab_worker"]
    )
    with SqliteState(settings.state.path) as state:
        state.execute("UPDATE users SET role = 'trader' WHERE id = ?", [uid])
    headers = _auth(token)
    for path in ("/api/strategies", "/api/universes", "/api/market/instruments", "/api/auth/me"):
        assert http.get(path, headers=headers).status_code == 403, path
    claim = http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=headers)
    assert claim.status_code == 403


def test_a_trader_cannot_mint_a_worker_token(auth, settings):
    from stonks.auth import PermissionDenied

    uid = add_user(settings.state.path, "t@example.com", Role.TRADER)
    with pytest.raises(PermissionDenied):
        auth.create_token(session_principal(uid, Role.TRADER), name="w", scopes=["lab_worker"])


def test_an_unknown_snapshot_is_not_found(http, worker_token):
    resp = http.get("/api/lab/worker/snapshots/20990101T000000000000Z", headers=_auth(worker_token))
    assert resp.status_code == 404


# ---- the queue over the API --------------------------------------------------------


def test_the_remote_worker_runs_a_lab_run_and_registers_the_result(api, remote, settings):
    job = api.lab.submit_lab_run(_request(register_strategy=True))
    assert remote.run_once() == job.id
    done = api.jobs.wait(job.id, timeout=5)
    assert done.status == "succeeded", done.error
    assert [r["test_id"] for r in done.result["survival_reports"]] == ["oos"]
    sid = done.result["registered_strategy_id"]
    assert api.strategies.get(sid).status == "shadow"
    with api.context.registry() as registry:
        assert type(registry.load(sid)).__name__ == "Momentum"
    with SqliteState(settings.state.path) as state:
        run = state.sql("SELECT verdict FROM lab_runs WHERE id = ?", [done.result["run_id"]])
        trials = state.sql(
            "SELECT COUNT(*) FROM lab_trials WHERE run_id = ?", [done.result["run_id"]]
        )
    assert run and trials[0][0] == 2
    assert remote.run_once() is None  # the queue is empty
    stats = LabQueue(settings.state.path).stats(lease_seconds=60)
    assert stats.outcomes["succeeded"] == 1 and stats.workers_alive == 1
    # the scratch stores are gone; the snapshot stays for the next job
    assert not any((remote.work_dir / "jobs").iterdir())
    assert remote.snapshots.current() is not None


def test_the_second_run_counts_the_first_runs_trials(api, remote):
    """P2: the seed carries the ledger, so the trial count grows across
    runs a remote worker ran."""
    first = api.lab.submit_lab_run(_request())
    assert remote.run_once() == first.id
    second = api.lab.submit_lab_run(_request())
    assert remote.run_once() == second.id
    a = api.jobs.wait(first.id, timeout=5).result
    b = api.jobs.wait(second.id, timeout=5).result
    assert b["n_trials_class"] == a["n_trials_class"] + 2


def test_the_remote_worker_runs_a_sweep(api, remote):
    job = api.lab.submit_sweep(
        SweepRequest(
            universe=["UP.US", "DOWN.US"],
            start=date(2025, 10, 1),
            end=date(2026, 4, 1),
            strategies=["momentum"],
            tuner="random",
            budget=1,
            survival_tests=["oos"],
            hypothesis="Momentum persists in this basket",  # REQ-LAB-RUN-12
            premortem="Chop",
        )
    )
    assert remote.run_once() == job.id
    done = api.jobs.wait(job.id, timeout=5)
    assert done.status == "succeeded", done.error


def test_a_job_naming_a_registered_strategy_waits_for_a_local_worker(api, remote, seeded):
    job = api.lab.submit_lab_run(_request(strategy=StrategyRef(strategy_id=seeded["active_id"])))
    assert remote.run_once() is None
    assert api.jobs.get(job.id).status == "queued"


def test_a_cancel_from_the_api_stops_the_remote_job(api, remote, monkeypatch):
    job = api.lab.submit_lab_run(_request(budget=1000))
    at_checkpoint = threading.Event()
    cancel_sent = threading.Event()
    check_cancelled = JobContext.check_cancelled

    def gated(ctx: JobContext) -> None:
        if ctx.job_id == job.id:
            at_checkpoint.set()
            cancel_sent.wait(timeout=120)
            ctx._cancel.wait(timeout=120)  # the remote heartbeat turns the cancel into this
        check_cancelled(ctx)

    monkeypatch.setattr(JobContext, "check_cancelled", gated)
    stop = threading.Event()
    thread = threading.Thread(target=remote.run_forever, args=(stop,), daemon=True)
    thread.start()
    try:
        assert at_checkpoint.wait(timeout=120), "the worker never reached a trial"
        requested = api.jobs.cancel(job.id)
        assert (requested.status, requested.message) == ("running", "cancellation requested")
        cancel_sent.set()
        done = api.jobs.wait(job.id, timeout=120)
        assert done.status == "cancelled", done.error
    finally:
        cancel_sent.set()
        stop.set()
        thread.join(timeout=120)
    assert not thread.is_alive()
    assert LabQueue(api.context.settings.state.path).stats(lease_seconds=60).workers_alive == 0


def test_a_stopping_remote_worker_requeues_its_job(api, remote, monkeypatch):
    job = api.lab.submit_lab_run(_request(budget=1000))
    at_checkpoint = threading.Event()
    stop_sent = threading.Event()
    check_cancelled = JobContext.check_cancelled

    def gated(ctx: JobContext) -> None:
        if ctx.job_id == job.id:
            at_checkpoint.set()
            stop_sent.wait(timeout=120)
        check_cancelled(ctx)

    monkeypatch.setattr(JobContext, "check_cancelled", gated)
    stop = threading.Event()
    thread = threading.Thread(target=remote.run_forever, args=(stop,), daemon=True)
    thread.start()
    try:
        assert at_checkpoint.wait(timeout=120), "the worker never reached a trial"
        stop.set()
        remote.request_stop()
    finally:
        stop_sent.set()
        stop.set()
        thread.join(timeout=120)
    assert not thread.is_alive()
    requeued = api.jobs.get(job.id)
    assert (requeued.status, requeued.error) == ("queued", None)
    assert LabQueue(api.context.settings.state.path).claim_next("w2", ["lab_run"]) == job.id


def test_a_lost_job_is_reported_to_the_worker_and_not_completed(api, http, worker_token):
    headers = _auth(worker_token)
    job = api.lab.submit_lab_run(_request())
    claim = http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=headers).json()
    assert claim["job"]["id"] == job.id
    assert claim["job"]["seed"]["lab_runs"] == []
    assert [s["id"] for s in claim["job"]["seed"]["strategies"]] == ["bah_active"]
    beat = http.post(
        f"/api/lab/worker/jobs/{job.id}/heartbeat",
        json={"worker_id": "w1", "progress": 0.5, "message": "tuning"},
        headers=headers,
    ).json()
    assert beat == {"running": True, "cancel_requested": False}
    assert api.jobs.get(job.id).message == "tuning"
    # another worker id holds nothing
    other = http.post(
        f"/api/lab/worker/jobs/{job.id}/heartbeat", json={"worker_id": "w2"}, headers=headers
    ).json()
    assert other["running"] is False
    foreign = http.post(
        f"/api/lab/worker/jobs/{job.id}/complete",
        json={"worker_id": "w2", "status": "succeeded", "result": {}},
        headers=headers,
    )
    assert foreign.status_code == 409
    LabQueue(api.context.settings.state.path).reap_stale(lease_seconds=0)
    lost = http.post(
        f"/api/lab/worker/jobs/{job.id}/heartbeat", json={"worker_id": "w1"}, headers=headers
    ).json()
    assert lost["running"] is False
    late = http.post(
        f"/api/lab/worker/jobs/{job.id}/complete",
        json={"worker_id": "w1", "status": "succeeded", "result": {}},
        headers=headers,
    )
    assert late.status_code == 409
    assert api.jobs.get(job.id).status == "failed"


# ---- a worker that never comes back --------------------------------------------------


def _wait_for(done, seconds: float = 10.0) -> bool:
    import time

    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if done():
            return True
        time.sleep(0.02)
    return False


def test_the_app_ends_the_job_of_a_worker_that_is_gone(offload_settings, seeded, fake_source):
    offload = offload_settings.lab.offload.model_copy(update={"lease_seconds": 0.3})
    offload_settings.lab = offload_settings.lab.model_copy(update={"offload": offload})
    svc = Services.create(AppContext(offload_settings, source_factory=lambda: fake_source))
    svc.start()
    try:
        job = svc.lab.submit_lab_run(_request())
        assert LabQueue(offload_settings.state.path).claim_next("w1", ["lab_run"]) == job.id
        svc.lab_workers.start_hosted()
        assert _wait_for(lambda: svc.jobs.get(job.id).status == "failed")
        assert "worker lost" in (svc.jobs.get(job.id).error or "")
    finally:
        svc.shutdown()


def test_a_pc_that_slept_does_not_end_the_jobs_that_slept_with_it(api, monkeypatch):
    """Every heartbeat is old when the PC wakes up, also those of live jobs."""
    from types import SimpleNamespace

    from stonks.app import lab_workers

    queue = LabQueue(api.context.settings.state.path)
    job = api.lab.submit_lab_run(_request())
    assert queue.claim_next("w1", ["lab_run"]) == job.id
    with api.context.state() as state:
        state.execute("UPDATE jobs SET heartbeat_at = '2020-01-01T00:00:00+00:00'")
    lease = api.context.settings.lab.offload.lease_seconds
    service = api.lab_workers
    clock = SimpleNamespace(wall=1_000_000.0, up=lease * 10)
    monkeypatch.setattr(
        lab_workers, "time", SimpleNamespace(time=lambda: clock.wall, monotonic=lambda: clock.up)
    )
    service._up_since = 0.0
    passed = iter([lease * 100, lease, None])  # the night, one more lease, the stop
    status: list[str] = []

    def wait(_seconds: float) -> bool:
        status.append(api.jobs.get(job.id).status)
        step = next(passed)
        if step is None:
            return True
        clock.wall += step
        clock.up += lease
        return False

    monkeypatch.setattr(service, "_stop", SimpleNamespace(wait=wait, set=lambda: None))
    service._look()
    # kept at the wake up, ended a lease later when still nobody beats
    assert status == ["running", "running", "failed"]


def test_a_claim_right_after_a_start_keeps_the_jobs_of_other_workers(api, http, worker_token):
    """While the app was down nobody could beat, and the worker may hold a result."""
    queue = LabQueue(api.context.settings.state.path)
    job = api.lab.submit_lab_run(_request())
    assert queue.claim_next("w1", ["lab_run"]) == job.id
    with api.context.state() as state:
        state.execute("UPDATE jobs SET heartbeat_at = '2020-01-01T00:00:00+00:00'")
    claim = http.post(
        "/api/lab/worker/claim", json={"worker_id": "w2"}, headers=_auth(worker_token)
    )
    assert claim.json() == {"job": None}
    assert api.jobs.get(job.id).status == "running"


def test_a_cancel_of_a_lost_workers_job_ends_it(api):
    queue = LabQueue(api.context.settings.state.path)
    job = api.lab.submit_lab_run(_request())
    assert queue.claim_next("w1", ["lab_run"]) == job.id
    with api.context.state() as state:
        state.execute("UPDATE jobs SET heartbeat_at = '2020-01-01T00:00:00+00:00'")
    assert api.jobs.cancel(job.id).status == "cancelled"


def test_the_worker_config_names_only_the_kinds_a_remote_worker_takes(http, worker_token):
    cfg = http.post(
        "/api/lab/worker/register",
        json={"worker_id": "w1", "host": "pc", "pid": 1, "cpus": 32},
        headers=_auth(worker_token),
    ).json()
    assert sorted(cfg["kinds"]) == ["lab_run", "lab_sweep"]
    assert cfg["lease_seconds"] == 120.0 and cfg["executor"] == "worker"


def test_a_remote_crash_keeps_its_raw_error_for_admins(api, http, worker_token):
    headers = _auth(worker_token)
    job = api.lab.submit_lab_run(_request())
    http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=headers)
    done = http.post(
        f"/api/lab/worker/jobs/{job.id}/complete",
        json={
            "worker_id": "w1",
            "status": "failed",
            "error": "The job stopped because of a problem on our side.",
            "error_detail": "TypeError: cannot pickle '_thread.lock' object",
        },
        headers=headers,
    )
    assert done.status_code == 200, done.text
    stored = api.jobs.get(job.id)
    assert stored.error == "The job stopped because of a problem on our side."
    assert stored.error_detail == "TypeError: cannot pickle '_thread.lock' object"


# ---- what the server takes from a worker -------------------------------------------


MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


def _upload(http, worker_token, job_id: str, *, result: dict, research: dict):
    return http.post(
        f"/api/lab/worker/jobs/{job_id}/complete",
        json={
            "worker_id": "w1",
            "status": "succeeded",
            "result": result,
            "research": research,
        },
        headers=_auth(worker_token),
    )


def _claimed(api, http, worker_token, owner_id: str | None = None):
    job = api.lab.submit_lab_run(_request(), owner_id=owner_id)
    http.post("/api/lab/worker/claim", json={"worker_id": "w1"}, headers=_auth(worker_token))
    return job


def _strategy_row(sid: str, class_path: str = MOMENTUM) -> dict:
    return {
        "id": sid,
        "class_path": class_path,
        "params_json": "{}",
        "artifact_path": sid,
        "status": "active",
        "created_at": "2026-01-01T00:00:00+00:00",
        "updated_at": "2026-01-01T00:00:00+00:00",
    }


def _run_row(run_id: str, class_path: str = MOMENTUM) -> dict:
    return {
        "id": run_id,
        "strategy_class": class_path,
        "tuner": "random",
        "objective": "sharpe",
        "budget": 1,
        "dataset_json": "{}",
        "manifest_json": "{}",
        "started_at": "2026-01-01T00:00:00+00:00",
        "verdict": "pass",
        "started_by": "user:somebody_else",
    }


def _file(path: str) -> dict:
    return {"path": path, "content_b64": base64.b64encode(b"{}").decode()}


@pytest.mark.parametrize("where", ["strategy", "run", "result"])
def test_an_unknown_class_fails_the_job_and_nothing_is_kept(
    api, http, worker_token, settings, where
):
    job = _claimed(api, http, worker_token)
    odd = "json:JSONDecoder"
    refused = _upload(
        http,
        worker_token,
        job.id,
        result={"class_path": odd if where == "result" else MOMENTUM, "verdict": "pass"},
        research={
            "lab_runs": [_run_row("r1", odd if where == "run" else MOMENTUM)],
            "strategies": [_strategy_row("s1", odd if where == "strategy" else MOMENTUM)],
        },
    )
    assert refused.status_code == 422
    done = api.jobs.get(job.id)  # not left running until its lease ends (P49)
    assert done.status == "failed" and done.result is None
    assert "Check that both run the same Stonks version" in done.error
    assert odd not in done.error and odd in done.error_detail
    with SqliteState(settings.state.path) as state:
        assert not state.sql("SELECT 1 FROM lab_runs")
        assert not state.sql("SELECT 1 FROM strategies WHERE id = 's1'")
    stats = LabQueue(settings.state.path).stats(lease_seconds=60)
    assert stats.running == 0


def test_the_owner_of_an_upload_is_the_person_who_queued_the_job(api, http, worker_token, settings):
    from stonks.app.strategy_access import author_ids

    owner = add_user(settings.state.path, "owner-of-job@example.com", Role.TRADER)
    job = _claimed(api, http, worker_token, owner_id=owner)
    done = _upload(
        http,
        worker_token,
        job.id,
        result={"class_path": MOMENTUM, "verdict": "pass", "registered_strategy_id": "s1"},
        research={"lab_runs": [_run_row("r1")], "strategies": [_strategy_row("s1")]},
    )
    assert done.status_code == 200, done.text
    with SqliteState(settings.state.path) as state:
        run = state.sql("SELECT job_id, started_by FROM lab_runs WHERE id = 'r1'")[0]
        assert (run["job_id"], run["started_by"]) == (job.id, f"user:{owner}")
        assert author_ids(state, ["s1"]) == {"s1": owner}
        assert state.sql("SELECT status FROM strategies WHERE id = 's1'")[0][0] == "shadow"


def test_a_model_trained_elsewhere_stays_there_and_the_job_says_so(
    api, http, worker_token, settings
):
    job = _claimed(api, http, worker_token)
    done = _upload(
        http,
        worker_token,
        job.id,
        result={
            "class_path": MOMENTUM,
            "verdict": "pass",
            "run_id": "r1",
            "registered_strategy_id": "s1",
            "fitted_sha256": "ab" * 32,
        },
        research={
            "lab_runs": [_run_row("r1")],
            "strategies": [_strategy_row("s1")],
            "files": [
                _file("s1/params.json"),
                _file("s1/model/model.joblib"),
                _file("_fitted/r1/model/model.joblib"),
            ],
        },
    )
    assert done.status_code == 200, done.text
    stored = api.jobs.get(job.id)
    assert stored.status == "succeeded" and "trained on another computer" in stored.message
    assert stored.result["registered_strategy_id"] is None
    assert stored.result["fitted_sha256"] is None
    artifacts = settings.registry.artifacts_dir
    assert not (artifacts / "s1").exists() and not (artifacts / "_fitted" / "r1").exists()
    with SqliteState(settings.state.path) as state:
        assert state.sql("SELECT 1 FROM lab_runs WHERE id = 'r1'")
        assert not state.sql("SELECT 1 FROM strategies WHERE id = 's1'")


def test_a_result_cannot_name_a_run_of_another_job(api, http, worker_token):
    first = _claimed(api, http, worker_token)
    _upload(http, worker_token, first.id, result={}, research={"lab_runs": [_run_row("r1")]})
    second = _claimed(api, http, worker_token)
    done = _upload(
        http,
        worker_token,
        second.id,
        result={
            "class_path": MOMENTUM,
            "verdict": "pass",
            "run_id": "r1",
            "registered_strategy_id": "bah_active",
            "fitted_sha256": "ab" * 32,
        },
        research={"lab_runs": [_run_row("r1")]},
    )
    assert done.status_code == 200, done.text
    result = api.jobs.get(second.id).result
    assert result["registered_strategy_id"] is None and result["fitted_sha256"] is None
