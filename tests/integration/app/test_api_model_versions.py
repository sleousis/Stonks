"""Roadmap 22.6 through the REST API: retrain into a candidate, read the
swap check, and swap only with a passing check or an override."""

from __future__ import annotations

import threading

import pytest

from stonks.app.errors import ConflictError
from stonks.app.model_versions import RETRAIN_JOB, RetrainRequest
from stonks.auth import Principal
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from tests.fixtures.lifecycle import MeanFit
from tests.integration.app.stepup import allow_step_up
from tests.integration.app.test_api import AUTH, _wait_job

LONG_REASON = "owner swap: the refit handles the new regime, see ticket 7"


@pytest.fixture
def ml_id(settings, seeded) -> str:
    with SqliteState(settings.state.path) as state:
        registry = StrategyRegistry(state=state, artifacts_dir=settings.registry.artifacts_dir)
        return registry.register(MeanFit({"ticker": "UP.US"}), reports=[], strategy_id="mf")


def _retrain(client, sid):
    resp = client.post(
        "/api/model-versions/retrain",
        json={"strategy_ids": [sid], "as_of": "2026-03-18", "tickers": ["UP.US"]},
        headers=AUTH,
    )
    assert resp.status_code == 202, resp.text
    job = _wait_job(client, resp.json()["id"])
    assert job["status"] == "succeeded", job
    return client.get(f"/api/model-versions/jobs/{job['id']}/result", headers=AUTH).json()


def test_retrain_check_and_governed_swap(app, client, ml_id):
    # STRAT3: a swap needs a fresh second factor; a bare token gets 403.
    token_swap = client.post(
        f"/api/strategies/{ml_id}/versions/2/swap", json={"reason": "by hand"}, headers=AUTH
    )
    assert token_swap.status_code == 403
    assert token_swap.json()["code"] == "step_up_required"
    allow_step_up(app)
    result = _retrain(client, ml_id)
    assert (result["candidates"], result["outcomes"][0]["version"]) == (1, 2)

    versions = client.get(f"/api/strategies/{ml_id}/versions", headers=AUTH).json()["items"]
    assert [(v["version"], v["status"]) for v in versions] == [(1, "live"), (2, "candidate")]
    assert versions[1]["book_id"] == f"{ml_id}@v2"
    candidates = client.get("/api/model-versions/candidates", headers=AUTH).json()["items"]
    assert [c["book_id"] for c in candidates] == [f"{ml_id}@v2"]

    check = client.get(f"/api/strategies/{ml_id}/versions/2/check", headers=AUTH).json()
    assert check["passed"] is False and check["live_version"] == 1
    calib = client.get(f"/api/strategies/{ml_id}/versions/2/calibration", headers=AUTH).json()
    assert (calib["n_forecasts"], calib["brier"], calib["bins"]) == (0, None, [])

    refused = client.post(
        f"/api/strategies/{ml_id}/versions/2/swap", json={"reason": "by hand"}, headers=AUTH
    )
    assert refused.status_code == 409
    assert {c["name"] for c in refused.json()["failing_checks"]} >= {"min_days"}
    short = client.post(
        f"/api/strategies/{ml_id}/versions/2/swap",
        json={"override": True, "reason": "short"},
        headers=AUTH,
    )
    assert short.status_code == 422

    swapped = client.post(
        f"/api/strategies/{ml_id}/versions/2/swap",
        json={"override": True, "reason": LONG_REASON},
        headers=AUTH,
    )
    assert swapped.status_code == 200, swapped.text
    assert swapped.json()["status"] == "live"

    history = client.get(f"/api/strategies/{ml_id}/versions/history", headers=AUTH).json()
    kinds = [(e["version"], e["kind"], e["to_status"]) for e in history["items"]]
    assert kinds == [
        (1, "baseline", "live"),
        (2, "candidate", "candidate"),
        (1, "swap", "archived"),
        (2, "swap", "live"),
    ]
    assert history["items"][-1]["override"] is True


def test_reject_and_unknown_ids(client, ml_id):
    _retrain(client, ml_id)
    no_reason = client.post(f"/api/strategies/{ml_id}/versions/2/reject", headers=AUTH)
    assert no_reason.status_code == 422
    ok = client.post(
        f"/api/strategies/{ml_id}/versions/2/reject", json={"reason": "worse fit"}, headers=AUTH
    )
    assert ok.json()["status"] == "rejected"
    assert client.get("/api/strategies/nope/versions", headers=AUTH).status_code == 404
    assert client.get(f"/api/strategies/{ml_id}/versions/9/check", headers=AUTH).status_code == 404
    missing = client.get(f"/api/strategies/{ml_id}/versions/9/calibration", headers=AUTH)
    assert missing.status_code == 404


def test_writes_need_permission(remote, ml_id):
    assert remote.post(f"/api/strategies/{ml_id}/versions/2/swap").status_code == 401
    assert remote.post("/api/model-versions/retrain").status_code == 401


def test_a_swap_is_refused_while_a_tick_or_an_engine_session_runs(app, client, ml_id, settings):
    """REQ-STRAT-XA-6: a swap takes effect at the next tick or session."""
    from stonks.engine.control import EngineControl
    from stonks.engine.settings import EngineBookSettings, control_dir_for
    from stonks.production.tick_lock import tick_lock

    allow_step_up(app)
    _retrain(client, ml_id)
    body = {"override": True, "reason": LONG_REASON}
    url = f"/api/strategies/{ml_id}/versions/2/swap"
    with SqliteState(settings.state.path) as state, tick_lock(state):
        busy = client.post(url, json=body, headers=AUTH)
    assert busy.status_code == 409, busy.text
    assert "a model swap cannot start" in busy.text

    services = app.state.services
    book = EngineBookSettings(id="b1", portfolio_id="pf_default", strategies=[ml_id])
    engine = settings.engine.model_copy(update={"books": [book]})
    services.context.settings = settings.model_copy(update={"engine": engine})
    control = EngineControl(control_dir_for(engine, settings.state.path))
    held = control.acquire()
    try:
        in_session = client.post(url, json=body, headers=AUTH)
    finally:
        held.release()
    assert in_session.status_code == 409, in_session.text
    assert "intraday engine is running a session" in in_session.text
    assert client.post(url, json=body, headers=AUTH).status_code == 200


def test_a_second_retrain_returns_the_running_job(app, client, ml_id):
    """REQ-STRAT-LIM-5: one retrain per strategy at a time."""
    service, runner = app.state.services.model_versions, app.state.services.runner
    release = threading.Event()
    started = threading.Event()

    def held(params, ctx):
        started.set()
        assert release.wait(30)
        return {"as_of": "2026-03-20", "candidates": 0, "failed": 0, "skipped": 0, "outcomes": []}

    registration = runner._handlers[RETRAIN_JOB]
    runner.register(RETRAIN_JOB, held, cancellable=True, operation=False, restart="wait")
    try:
        url = "/api/model-versions/retrain"
        first = client.post(url, headers=AUTH).json()
        assert started.wait(10)
        again = client.post(url, headers=AUTH)
        assert again.status_code == 202
        assert again.json()["id"] == first["id"]
        one = client.post(url, json={"strategy_ids": [ml_id]}, headers=AUTH).json()
        assert one["id"] == first["id"]
        # the scheduler joins it too, another person cannot see it
        joined = service.submit_retrain(RetrainRequest(), actor="scheduler")
        assert joined.id == first["id"]
        trader = Principal.create(
            user_id="u_other",
            kind="human",
            role="trader",
            scopes=["read", "lab"],
            mfa_fresh=False,
            via="session",
        )
        with pytest.raises(ConflictError, match="already being retrained"):
            service.submit_retrain(
                RetrainRequest(), actor="other", owner_id="u_other", principal=trader
            )
        assert len(runner.store.pending([RETRAIN_JOB])) == 1
        # a strategy the running job does not cover gets its own job
        assert service._covering_job([ml_id, "other"]) is None
    finally:
        release.set()
        runner._handlers[RETRAIN_JOB] = registration


def test_an_admin_rolls_back_to_the_previous_version_through_the_logged_swap(app, client, ml_id):
    """REQ-STRAT-MODEL-19, with the lineage of each version (REQ-STRAT-MODEL-16)."""
    allow_step_up(app)
    _retrain(client, ml_id)
    before = client.get(f"/api/strategies/{ml_id}/versions", headers=AUTH).json()["items"]
    assert before[1]["lineage"]["data_hash"] and before[1]["lineage"]["stonks_version"]
    assert [v["can_roll_back"] for v in before] == [False, False]
    url = f"/api/strategies/{ml_id}/versions"
    assert client.post(f"{url}/2/swap", json={"override": True, "reason": LONG_REASON},
                       headers=AUTH).status_code == 200  # fmt: skip
    after = client.get(url, headers=AUTH).json()["items"]
    assert [(v["version"], v["status"], v["can_roll_back"]) for v in after] == [
        (1, "archived", True),
        (2, "live", False),
    ]
    short = client.post(f"{url}/1/rollback", json={"reason": "too short"}, headers=AUTH)
    assert short.status_code == 422
    wrong = client.post(f"{url}/2/rollback", json={"reason": LONG_REASON}, headers=AUTH)
    assert wrong.status_code == 422
    rolled = client.post(f"{url}/1/rollback", json={"reason": LONG_REASON}, headers=AUTH)
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["status"] == "live"
    history = client.get(f"{url}/history", headers=AUTH).json()["items"]
    assert [(e["version"], e["kind"], e["from_status"], e["to_status"]) for e in history[-2:]] == [
        (2, "swap", "live", "archived"),
        (1, "swap", "archived", "live"),
    ]
    assert history[-1]["reason"] == f"rollback: {LONG_REASON}"


def test_only_an_admin_may_roll_back(app, client, ml_id):
    from stonks.auth.errors import PermissionDenied

    allow_step_up(app)
    _retrain(client, ml_id)
    url = f"/api/strategies/{ml_id}/versions"
    client.post(f"{url}/2/swap", json={"override": True, "reason": LONG_REASON}, headers=AUTH)
    trader = Principal.create(
        user_id="u_author", kind="human", role="trader", scopes=["read", "paper", "trade"],
        mfa_fresh=True, via="session",
    )  # fmt: skip
    service = app.state.services.model_versions
    with pytest.raises(PermissionDenied, match="admin"):
        service.rollback(ml_id, 1, actor=trader.actor, reason=LONG_REASON, principal=trader)
    token = client.post(f"{url}/1/rollback", json={"reason": LONG_REASON})
    assert token.status_code == 401
