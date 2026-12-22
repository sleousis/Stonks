"""Verify from the console (REQ-LAB-REPRO-7), the stale label
(REQ-LAB-STATE-3) and when the data was read (REQ-UX-RESIL-7), over the
API."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

import stonks.app.lab_verify as verify_module
from stonks.app.context import AppContext
from stonks.app.lab_verify import LabVerifyService, VerifyRequest
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.lab.verify import VerifyReport, VerifyTarget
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


@pytest.mark.parametrize(("asker", "sees"), [("alice", True), ("bob", False), (None, True)])
def test_checking_a_result_never_gives_away_a_private_universe(
    client, settings, people, monkeypatch, asker, sees
):
    """Anybody may check any result again, and the tickers that changed are
    members of the universe it ran on (REQ-UNIV-OPEN-5)."""
    with SqliteState(settings.state.path) as state:
        state.execute(
            "INSERT INTO universe_access (universe_id, owner_id, shared, created_at, updated_at)"
            " VALUES ('hers', ?, 0, '2026-01-01', '2026-01-01')",
            [people["alice"]["id"]],
        )
    manifest = {"dataset": {"universe_id": "hers", "universe": ["UP.US"]}}
    monkeypatch.setattr(
        verify_module,
        "resolve_target",
        lambda state, registry, artifacts, key: VerifyTarget(
            target=key, kind="run", class_path=CLASS, params={}, manifest=manifest, run_id=key
        ),
    )
    monkeypatch.setattr(
        verify_module,
        "verify",
        lambda target, **_: VerifyReport(
            target=target.target,
            kind="run",
            class_path=CLASS,
            run_id=target.target,
            objective="sharpe",
            tolerance=0.05,
            data_changed=True,
            changed_tickers=["UP.US"],
            restated_tickers=["UP.US"],
            universe_changed_tickers=["UP.US"],
        ),
    )
    who = people[asker]["id"] if asker else None
    service = LabVerifyService(AppContext(settings))
    (report,) = service.verify(VerifyRequest(targets=["lab_x"]), requested_by=who).reports
    named = [report.changed_tickers, report.restated_tickers, report.universe_changed_tickers]
    assert named == ([["UP.US"]] * 3 if sees else [[]] * 3)
    assert report.data_changed is True  # that something changed is still said
    if asker:
        checks = client.get("/api/lab/verify/checks", headers=people[asker]["headers"]).json()
        assert checks["checks"][0]["report"]["changed_tickers"] == (["UP.US"] if sees else [])


def test_a_viewer_can_neither_start_nor_read_checks(client, people):
    vic = people["vic"]["headers"]
    assert client.post("/api/lab/verify", json={"targets": []}, headers=vic).status_code == 403
    assert client.get("/api/lab/verify/checks", headers=vic).status_code == 403
