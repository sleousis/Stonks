"""What a lab run found, kept with its ledger row (REQ-LAB-UI-7)."""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta

import pytest

from stonks.app.lab_outcome import (
    MAX_CURVE_POINTS,
    LabRunOutcome,
    curve_points,
    load_outcome,
    save_outcome,
)
from stonks.app.lab_views import BenchmarkStatsView
from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.store.state import SqliteState


def _days(n: int) -> list[date]:
    return [date(2020, 1, 1) + timedelta(days=i) for i in range(n)]


def test_a_short_curve_is_kept_whole():
    points = curve_points(_days(3), [1.0, 2.0, 3.0])
    assert [p.value for p in points] == [1.0, 2.0, 3.0]


def test_a_long_curve_is_thinned_and_keeps_both_ends():
    n = 5_000
    points = curve_points(_days(n), [float(i) for i in range(n)])
    assert len(points) == MAX_CURVE_POINTS
    assert (points[0].value, points[-1].value) == (0.0, n - 1.0)


@pytest.fixture
def run(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    spec = LabRunSpec(strategy_class="m:C", tuner="random", objective="sharpe", budget=1, seed=0)
    trials = [TrialRecord(0, {"a": 1}, 0.5, 100, "ok")]
    run_id = TrialLedger(state, tmp_path / "artifacts").record_run(spec, trials, verdict="pass")
    yield state, run_id
    state.close()


def test_without_names_drops_the_members_and_keeps_the_figures():
    figures = dict.fromkeys(BenchmarkStatsView.model_fields, 0.1)
    bench = BenchmarkStatsView(
        **{**figures, "name": "EW", "spec": "EW", "n_obs": 5, "members": ["UP.US"],
           "excluded": ["NEW.US"]}
    )  # fmt: skip
    hidden = LabRunOutcome(benchmark=bench, validation_return=0.2).without_names()
    assert hidden.benchmark is not None and hidden.validation_return == 0.2
    assert (hidden.benchmark.members, hidden.benchmark.excluded) == ([], [])
    assert hidden.benchmark.benchmark_cagr == 0.1
    assert bench.members == ["UP.US"]


def test_a_result_is_written_once(run):
    state, run_id = run
    assert load_outcome(state, run_id) is None
    save_outcome(state, run_id, LabRunOutcome(validation_return=0.1))
    save_outcome(state, run_id, LabRunOutcome(validation_return=0.9))
    found = load_outcome(state, run_id)
    assert found is not None and found.validation_return == 0.1
    with pytest.raises(sqlite3.DatabaseError, match="never changes"):
        state.execute("UPDATE lab_run_results SET result_json = '{}'")
