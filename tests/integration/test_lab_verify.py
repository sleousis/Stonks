"""Roadmap 23.9: ``lab verify`` reruns a stored lab result and reports
whether a restatement moved it."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.backtest.costs import CostModelSettings
from stonks.config import Settings
from stonks.lab.dataset import LabDataset
from stonks.lab.objectives import SharpeObjective
from stonks.lab.runner import LabRunner
from stonks.lab.survival.base import SurvivalSuite
from stonks.lab.survival.oos import OutOfSampleTest
from stonks.lab.trials import TrialLedger
from stonks.lab.tuning.random import RandomTuner
from stonks.lab.verify import resolve_target, verify
from stonks.registry.artifact import update_meta
from stonks.registry.store import StrategyRegistry
from stonks.store.state import SqliteState
from stonks.strategies.examples.momentum import Momentum


@pytest.fixture
def run(tmp_path, lake_trending):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    artifacts = tmp_path / "artifacts"
    ds = LabDataset(
        lake=lake_trending,
        universe=["UP.US", "DOWN.US", "FLAT.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        train_ratio=0.6,
        costs=CostModelSettings(),
    )
    runner = LabRunner(
        tuner=RandomTuner(seed=4),
        objective=SharpeObjective(),
        suite=SurvivalSuite([OutOfSampleTest(min_sharpe=-10.0, max_drawdown_limit=-0.99)]),
        budget=4,
        ledger=TrialLedger(state, artifacts),
        settings=Settings(),
    )
    result = runner.run(Momentum, ds, hypothesis="trend persists")
    registry = StrategyRegistry(state, artifacts)
    sid = registry.register(result.strategy, result.survival_reports)
    update_meta(artifacts / sid, result.artifact_meta)
    yield state, registry, artifacts, result, sid, lake_trending
    state.close()


def test_an_untouched_run_reproduces(run):
    state, registry, artifacts, result, sid, lake = run
    for key in (result.run_id, sid):
        target = resolve_target(state, registry, artifacts, key)
        report = verify(target, lake=lake, settings=Settings(), tolerance=1e-9)
        assert report.error is None, report.error
        assert report.data_changed is False and report.changed_tickers == []
        assert report.config_changed is False
        assert report.stored_score == pytest.approx(result.best_score)
        assert report.current_score == pytest.approx(result.best_score)
        assert report.moved is False
    assert resolve_target(state, registry, artifacts, sid).kind == "strategy"


def test_a_restated_bar_is_found_and_moves_the_result(run):
    state, registry, artifacts, result, sid, lake = run
    lake.con.execute(
        "UPDATE bars SET close = close * 1.5, adj_close = adj_close * 1.5"
        " WHERE ticker = 'UP.US' AND timestamp >= '2025-11-01' AND timestamp < '2025-12-01'"
    )
    target = resolve_target(state, registry, artifacts, result.run_id)
    report = verify(target, lake=lake, settings=Settings(), tolerance=1e-6)
    assert report.data_changed is True
    assert report.changed_tickers == ["UP.US"]
    assert report.current_score != pytest.approx(result.best_score)
    assert report.moved is True
    assert report.as_dict()["score_delta"] == pytest.approx(report.score_delta)


def test_unknown_target(run):
    state, registry, artifacts, *_ = run
    with pytest.raises(KeyError):
        resolve_target(state, registry, artifacts, "nope")


def test_a_restated_statement_is_reported_without_moving_a_price_strategy(run):
    import pandas as pd

    state, registry, artifacts, result, sid, lake = run
    row = {"ticker": "UP.US", "period_end": date(2025, 9, 30), "frequency": "Q"}
    lake.upsert_income_statement(pd.DataFrame([{**row, "revenue": 1.0}]))
    lake.upsert_income_statement(pd.DataFrame([{**row, "revenue": 2.0}]))  # the restatement
    target = resolve_target(state, registry, artifacts, result.run_id)
    report = verify(target, lake=lake, settings=Settings(), tolerance=1e-9)
    assert report.data_changed is True
    assert report.changed_tickers == ["UP.US"]
    assert report.restated_tickers == ["UP.US"]
    assert report.moved is False  # momentum reads no statements
    assert report.as_dict()["restated_tickers"] == ["UP.US"]


def test_statements_after_the_window_are_not_a_change(run):
    import pandas as pd

    state, registry, artifacts, result, sid, lake = run
    row = {"ticker": "UP.US", "period_end": date(2026, 6, 30), "frequency": "Q"}
    lake.upsert_income_statement(pd.DataFrame([{**row, "revenue": 1.0}]))
    target = resolve_target(state, registry, artifacts, result.run_id)
    report = verify(target, lake=lake, settings=Settings(), tolerance=1e-9)
    assert report.data_changed is False and report.restated_tickers == []


def test_a_fingerprint_stored_before_statements_were_hashed_still_matches(run):
    from stonks.lab.manifest import refingerprint

    *_, result, _sid, lake = run
    stored = dict(result.manifest["data_fingerprint"])
    stored.pop("statements")
    current = refingerprint(lake, stored)
    assert "statements" not in current


# ---- REQ-LAB-REPRO-8: rerun the whole suite ----------------------------------


def _keep_suite(state, run_id: str, passed: dict[str, bool]) -> None:
    """The results the app keeps beside the ledger row (``lab_run_results``)."""
    import json

    reports = [{"test_id": t, "passed": p, "metrics": {}, "notes": ""} for t, p in passed.items()]
    state.execute(
        "INSERT INTO lab_run_results (run_id, result_json, recorded_at) VALUES (?, ?, ?)",
        [run_id, json.dumps({"survival_reports": reports}), "2026-04-02T00:00:00+00:00"],
    )


def _suite_verify(state, registry, artifacts, lake, key):
    target = resolve_target(state, registry, artifacts, key)
    return verify(
        target,
        lake=lake,
        settings=Settings(),
        tolerance=1e-9,
        suite=True,
        ledger=TrialLedger(state, artifacts),
    )


def test_the_suite_reruns_the_same_and_moves_nothing(run):
    state, registry, artifacts, result, sid, lake = run
    _keep_suite(state, result.run_id, {r.test_id: r.passed for r in result.survival_reports})
    (stored,) = result.survival_reports
    for key in (result.run_id, sid):
        report = _suite_verify(state, registry, artifacts, lake, key)
        assert report.error is None, report.error
        assert report.suite_checked is True
        assert [(c.test_id, c.stored_passed, c.current_passed) for c in report.suite] == [
            ("oos", stored.passed, stored.passed)
        ]
        assert report.suite_changed == [] and report.moved is False


def test_a_test_whose_pass_or_fail_changed_is_reported_and_moves_the_result(run):
    state, registry, artifacts, result, sid, lake = run
    (real,) = result.survival_reports
    _keep_suite(state, result.run_id, {"oos": not real.passed})  # stored the other way
    report = _suite_verify(state, registry, artifacts, lake, result.run_id)
    assert report.suite_changed == ["oos"]
    assert report.moved is True
    (check,) = report.as_dict()["suite"]
    assert check == {
        "test_id": "oos",
        "stored_passed": not real.passed,
        "current_passed": real.passed,
        "changed": True,
        "note": None,
    }


def test_a_run_with_no_kept_results_is_rerun_but_not_compared(run):
    state, registry, artifacts, result, sid, lake = run
    report = _suite_verify(state, registry, artifacts, lake, result.run_id)
    (check,) = report.suite
    assert check.current_passed is result.survival_reports[0].passed
    assert check.stored_passed is None
    assert check.note == "the run kept no test results to compare with"
    assert report.moved is False


def test_without_suite_nothing_reruns(run):
    state, registry, artifacts, result, sid, lake = run
    target = resolve_target(state, registry, artifacts, result.run_id)
    report = verify(target, lake=lake, settings=Settings(), tolerance=1e-9)
    assert report.suite_checked is False and report.suite == []
    assert report.as_dict()["suite_changed"] == []


def test_a_manifest_without_a_recipe_says_so(run):
    import dataclasses

    state, registry, artifacts, result, sid, lake = run
    target = resolve_target(state, registry, artifacts, result.run_id)
    manifest = {k: v for k, v in target.manifest.items() if k != "recipe"}
    bare = dataclasses.replace(target, manifest=manifest)
    report = verify(bare, lake=lake, settings=Settings(), tolerance=1e-9, suite=True)
    assert report.suite == []
    assert "robustness tests could not run again" in (report.error or "")


def test_a_test_that_judges_the_search_gets_the_runs_trials(tmp_path, lake_trending):
    """Deflated Sharpe reads the run's trials through ``bind_run``; the rerun
    hands it the ledger's trials and the class count as it stood then, so a
    later run of the class does not flip it."""
    from stonks.lab.survival.deflated_sharpe import DeflatedSharpeTest

    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    artifacts = tmp_path / "artifacts"
    ds = LabDataset(
        lake=lake_trending,
        universe=["UP.US", "DOWN.US", "FLAT.US"],
        start=date(2025, 10, 1),
        end=date(2026, 4, 1),
        train_ratio=0.6,
        costs=CostModelSettings(),
    )

    def _run():
        return LabRunner(
            tuner=RandomTuner(seed=4),
            objective=SharpeObjective(),
            suite=SurvivalSuite([DeflatedSharpeTest(min_dsr=0.8)]),
            budget=4,
            ledger=TrialLedger(state, artifacts),
            settings=Settings(),
        ).run(Momentum, ds, hypothesis="trend persists")

    first = _run()
    _keep_suite(state, first.run_id, {r.test_id: r.passed for r in first.survival_reports})
    _run()  # a later run adds trials to the class
    registry = StrategyRegistry(state, artifacts)
    report = _suite_verify(state, registry, artifacts, lake_trending, first.run_id)
    (check,) = report.suite
    assert check.test_id == "deflated_sharpe" and check.note is None
    assert check.current_passed == check.stored_passed
    assert report.suite_changed == []
    state.close()
