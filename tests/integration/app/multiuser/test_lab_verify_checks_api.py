"""Verify from the console (REQ-LAB-REPRO-7), the stale label
(REQ-LAB-STATE-3) and when the data was read (REQ-UX-RESIL-7), over the
API."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.lab.verify import VerifyReport
from stonks.lab.verify_checks import VerifyCheckStore
from stonks.store.state import SqliteState

CLASS = "stonks.strategies.examples.momentum:Momentum"


def _record(settings) -> str:
    with SqliteState(settings.state.path) as state:
        ledger = TrialLedger(state, settings.registry.artifacts_dir)
        spec = LabRunSpec(
            strategy_class=CLASS,
            hypothesis="trend persists",
            tuner="random",
            objective="sharpe",
            budget=1,
            seed=0,
            dataset={
                "universe": ["UP.US"],
                "full_window": ["2025-10-01", "2026-04-01"],
                "interval": "1d",
            },
            manifest={"created_at": "2026-04-02T08:30:00+00:00"},
        )
        return ledger.record_run(
            spec, [TrialRecord(trial_index=0, params={"lookback_days": 5}, score=1.0)]
        )


def _check(settings, run_id: str, at: datetime, **over) -> None:
    report = VerifyReport(
        target=run_id,
        kind="run",
        class_path=CLASS,
        run_id=run_id,
        objective="sharpe",
        tolerance=0.05,
        stored_score=1.0,
        current_score=1.0,
        **over,
    )
    with SqliteState(settings.state.path) as state:
        VerifyCheckStore(state).record([report.as_dict()], now=at)


def test_a_run_says_when_its_data_was_read(client, settings, people):
    run_id = _record(settings)
    body = client.get(f"/api/lab/ledger/{run_id}", headers=people["alice"]["headers"]).json()
    assert body["data_read_at"].startswith("2026-04-02T08:30:00")
    assert (body["start"], body["end"]) == ("2025-10-01", "2026-04-01")
    assert body["stale"] is False and body["last_verified_at"] is None


def test_a_later_check_that_found_changed_data_marks_the_run_stale(client, settings, people):
    run_id = _record(settings)
    headers = people["alice"]["headers"]
    _check(settings, run_id, datetime(2026, 12, 1, tzinfo=UTC), data_changed=True)
    detail = client.get(f"/api/lab/ledger/{run_id}", headers=headers).json()
    assert detail["stale"] is True
    assert detail["last_verified_at"].startswith("2026-12-01")
    listed = client.get("/api/lab/ledger", headers=headers).json()["items"]
    assert [(r["id"], r["stale"]) for r in listed] == [(run_id, True)]

    # a newer check that finds it again clears the label
    _check(settings, run_id, datetime(2026, 12, 8, tzinfo=UTC))
    again = client.get(f"/api/lab/ledger/{run_id}", headers=headers).json()
    assert again["stale"] is False and again["last_verified_at"].startswith("2026-12-08")


def test_recent_checks_are_listed_newest_first(client, settings, people):
    run_id = _record(settings)
    _check(
        settings,
        run_id,
        datetime(2026, 12, 1, tzinfo=UTC),
        code_changed=True,
        code_from="aaa",
        code_to="bbb",
        data_changed=True,
        changed_tickers=["UP.US"],
    )
    _check(settings, "other", datetime(2026, 12, 2, tzinfo=UTC))
    headers = people["bob"]["headers"]
    body = client.get("/api/lab/verify/checks", headers=headers)
    assert body.status_code == 200, body.text
    assert [c["report"]["target"] for c in body.json()["checks"]] == ["other", run_id]
    mine = client.get("/api/lab/verify/checks", params={"target": run_id}, headers=headers)
    (check,) = mine.json()["checks"]
    assert check["report"]["code_note"] == "Code changed since this run: aaa to bbb"
    assert check["report"]["stored_score"] == 1.0
    # the weekly job ran it: the tickers it names show to admins only
    assert check["report"]["changed_tickers"] == []
    admin = client.get(
        "/api/lab/verify/checks", params={"target": run_id}, headers=people["ada"]["headers"]
    )
    assert admin.json()["checks"][0]["report"]["changed_tickers"] == ["UP.US"]


def test_a_viewer_can_neither_start_nor_read_checks(client, people):
    vic = people["vic"]["headers"]
    assert client.post("/api/lab/verify", json={"targets": []}, headers=vic).status_code == 403
    assert client.get("/api/lab/verify/checks", headers=vic).status_code == 403
