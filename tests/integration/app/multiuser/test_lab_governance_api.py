"""Lab governance over the API with several people: the fairness cap
(REQ-LAB-PAR-5), request limits (REQ-LAB-PERF-1, REQ-LAB-SWEEP-6), the
lockbox (REQ-LAB-DATA-12) and the periodic strategy review
(REQ-STRAT-MON-4)."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from stonks.lab.governance import LabFairnessSettings, LabLimitSettings, lockbox_start
from stonks.store.state import SqliteState

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
HYPOTHESIS = {"hypothesis": "Winners keep winning for months", "premortem": "Chop"}


@pytest.fixture(autouse=True)
def _small_caps(settings):
    settings.lab.fairness = LabFairnessSettings(max_running=1, max_queued=1)
    settings.lab.limits = LabLimitSettings(max_tickers=3, max_sweep_strategies=2)


def _backtest(**over) -> dict:
    body = {
        "strategy": {"class_path": MOMENTUM},
        "universe": ["UP.US"],
        "start": "2025-10-01",
        "end": "2026-01-01",
    }
    return body | over


def _fill(settings, owner: str, n: int) -> None:
    with SqliteState(settings.state.path) as state:
        for _ in range(n):
            state.execute(
                "INSERT INTO jobs (id, kind, params_json, status, progress, created_at, owner_id)"
                " VALUES (?, 'lab_run', '{}', 'queued', 0, ?, ?)",
                [uuid.uuid4().hex, datetime.now(UTC).isoformat(), owner],
            )


def test_a_person_at_the_fairness_cap_is_refused_and_others_are_not(client, people, settings):
    """REQ-LAB-PAR-5: one person cannot fill the queue for everyone."""
    _fill(settings, people["alice"]["id"], 2)
    refused = client.post(
        "/api/lab/backtests", json=_backtest(), headers=people["alice"]["headers"]
    )
    assert refused.status_code == 429, refused.text
    assert refused.json()["code"] == "lab_queue_full"
    assert "Wait for one to finish" in refused.json()["detail"]
    bob = client.post("/api/lab/backtests", json=_backtest(), headers=people["bob"]["headers"])
    assert bob.status_code == 202, bob.text
    _fill(settings, people["ada"]["id"], 5)
    ada = client.post("/api/lab/backtests", json=_backtest(), headers=people["ada"]["headers"])
    assert ada.status_code == 202, ada.text  # admins are exempt


def test_a_request_over_the_limits_is_refused_before_any_job(client, people):
    """REQ-LAB-PERF-1 and REQ-LAB-SWEEP-6: refused in words, nothing queued."""
    headers = people["alice"]["headers"]
    many = _backtest(universe=["A.US", "B.US", "C.US", "D.US"])
    resp = client.post("/api/lab/backtests", json=many, headers=headers)
    assert resp.status_code == 422
    assert "4 tickers is more than the 3" in resp.json()["detail"]
    run = client.post(
        "/api/lab/runs", json=_backtest(start="1980-01-01", end="2025-01-01"), headers=headers
    )
    assert run.status_code == 422
    assert "30 years of daily bars" in run.json()["detail"]
    sweep = {
        "universe": ["UP.US"],
        "start": "2025-10-01",
        "end": "2026-01-01",
        "strategies": ["buy_and_hold", "momentum", "ma_crossover"],
        **HYPOTHESIS,
    }
    resp = client.post("/api/lab/sweeps", json=sweep, headers=headers)
    assert resp.status_code == 422, resp.text
    assert "3 strategies is more than the 2" in resp.json()["detail"]
    assert client.get("/api/jobs", headers=headers).json()["total"] == 0


def test_a_sweep_without_a_hypothesis_is_refused(client, people):
    """REQ-LAB-RUN-12: a sweep is a search, so it says what it looks for."""
    sweep = {"universe": ["UP.US"], "start": "2025-10-01", "end": "2026-01-01"}
    resp = client.post("/api/lab/sweeps", json=sweep, headers=people["alice"]["headers"])
    assert resp.status_code == 422
    assert "hypothesis" in resp.text


@pytest.mark.lockbox
def test_the_lockbox_is_opened_only_by_an_admin_with_a_reason(client, people, settings):
    """REQ-LAB-DATA-12: the last 12 months are kept back from lab runs."""
    today = datetime.now(UTC).date()
    begin = lockbox_start(today, 12)
    assert begin is not None
    recent = _backtest(start=(begin - timedelta(days=200)).isoformat(), end=today.isoformat())
    alice, ada = people["alice"]["headers"], people["ada"]["headers"]

    refused = client.post("/api/lab/runs", json=recent, headers=alice)
    assert refused.status_code == 422
    assert f"the lockbox, the last 12 months from {begin}" in refused.json()["detail"]
    reason = {"open_lockbox_reason": "Final check before approval"}
    assert client.post("/api/lab/runs", json=recent | reason, headers=alice).status_code == 403

    # a window that ends before the lockbox needs nothing
    before = _backtest(
        start=(begin - timedelta(days=300)).isoformat(),
        end=(begin - timedelta(days=1)).isoformat(),
        survival_tests=["oos"],
        budget=1,
    )
    assert client.post("/api/lab/runs", json=before, headers=alice).status_code == 202
    # backtests are not lab runs
    assert client.post("/api/lab/backtests", json=recent, headers=ada).status_code == 202

    opened = client.post(
        "/api/lab/runs",
        json=recent | reason | {"survival_tests": ["oos"], "budget": 1},
        headers=ada,
    )
    assert opened.status_code == 202, opened.text
    view = client.get("/api/lab/lockbox", headers=alice).json()
    assert view["months"] == 12
    assert view["start"] == begin.isoformat()
    [opening] = view["openings"]
    assert opening["strategy_class"] == MOMENTUM
    assert opening["opened_by"] == f"user:{people['ada']['id']}"
    assert opening["reason"] == "Final check before approval"
    assert opening["job_id"] == opened.json()["id"]


def test_the_lockbox_is_off_in_other_tests(client, people):
    assert (
        client.get("/api/lab/lockbox", headers=people["alice"]["headers"]).json()["start"] is None
    )


def test_an_admin_marks_an_approved_strategy_reviewed(client, people, seeded):
    """REQ-STRAT-MON-4: the review sets the next date; traders cannot."""
    sid = seeded["active_id"]
    path = f"/api/strategies/{sid}/review"
    assert (
        client.post(path, json={"notes": "ok"}, headers=people["alice"]["headers"]).status_code
        == 403
    )
    resp = client.post(
        path, json={"notes": "Trades like its lab result"}, headers=people["ada"]["headers"]
    )
    assert resp.status_code == 200, resp.text
    review = resp.json()["review"]
    today = datetime.now(UTC).date()
    assert review["last_reviewed_at"] == today.isoformat()
    assert review["last_reviewed_by"] == f"user:{people['ada']['id']}"
    assert review["next_review_on"] == (today + timedelta(days=180)).isoformat()  # on paper (INV-7)
    assert review["due"] is False
    listed = client.get("/api/strategies?status=active", headers=people["alice"]["headers"]).json()
    assert next(s for s in listed["items"] if s["id"] == sid)["review"]["next_review_on"]
    shadow = client.post(
        f"/api/strategies/{seeded['shadow_id']}/review", headers=people["ada"]["headers"]
    )
    assert shadow.status_code == 409


def test_a_review_outcome_is_logged_and_retire_stops_the_strategy(client, people, seeded):
    """REQ-STRAT-MON-5: passed, watch or retire with a reason, logged as an
    intervention. Retire goes through the one status writer."""
    sid = seeded["active_id"]
    path = f"/api/strategies/{sid}/review"
    admin = people["ada"]["headers"]
    no_reason = client.post(path, json={"outcome": "watch"}, headers=admin)
    assert no_reason.status_code == 422, no_reason.text
    watch = client.post(
        path, json={"outcome": "watch", "notes": "Slippage is above the model"}, headers=admin
    )
    assert watch.status_code == 200, watch.text
    body = watch.json()
    assert body["status"] == "active"
    assert body["review"]["last_outcome"] == "watch"
    logged = [c for c in body["status_history"] if c["kind"] == "review"]
    assert [c["reason"] for c in logged] == ["Periodic review: watch. Slippage is above the model"]
    assert logged[0]["actor"] == f"user:{people['ada']['id']}"
    retire = client.post(
        path, json={"outcome": "retire", "notes": "The edge is gone"}, headers=admin
    )
    assert retire.status_code == 200, retire.text
    body = retire.json()
    assert body["status"] == "retired"
    last = body["status_history"][-1]
    assert (last["kind"], last["to_status"]) == ("status", "retired")
    assert last["reason"] == "Periodic review: retire. The edge is gone"
    assert [c["kind"] for c in body["status_history"]].count("review") == 2
