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
    price_currency,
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


@pytest.mark.parametrize(
    ("tickers", "expected"),
    [
        (["A.US", "B.US"], "USD"),
        (["L.LSE", "P.LSE"], "GBX"),  # research keeps pence
        (["A.US", "L.LSE"], None),
        (["A.US", "BLANK.US"], None),
        (["A.US", "GONE.US"], None),
        ([], None),
    ],
)
def test_the_curves_name_a_currency_only_when_every_ticker_shares_it(lake, tickers, expected):
    for ticker, currency in [
        ("A.US", "USD"),
        ("B.US", "USD"),
        ("L.LSE", "GBX"),
        ("P.LSE", "GBp"),
        ("BLANK.US", None),
    ]:
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, currency) VALUES (?, 'equity', ?)",
            [ticker, currency],
        )
    assert price_currency(lake, tickers) == expected


def test_a_result_is_written_once(run):
    state, run_id = run
    assert load_outcome(state, run_id) is None
    save_outcome(state, run_id, LabRunOutcome(validation_return=0.1))
    save_outcome(state, run_id, LabRunOutcome(validation_return=0.9))
    found = load_outcome(state, run_id)
    assert found is not None and found.validation_return == 0.1
    with pytest.raises(sqlite3.DatabaseError, match="never changes"):
        state.execute("UPDATE lab_run_results SET result_json = '{}'")


# ---- REQ-LAB-SURV-15 -------------------------------------------------------


class _Validation:
    """A validation report: a Sharpe over two years of dates."""

    def __init__(self, sharpe: float, days: int = 731) -> None:
        self.sharpe = sharpe
        self.equity_dates = [date(2022, 1, 1), date(2022, 1, 1) + timedelta(days=days)]
        self.equity_curve = [1.0, 1.2]
        self.final_return = 0.2
        self.max_drawdown = -0.1
        self.benchmark = None


def test_the_outcome_carries_a_haircut_sharpe_for_the_trial_count():
    from stonks.app.lab_outcome import outcome_of
    from stonks.stats.sharpe import haircut_sharpe

    outcome = outcome_of([], _Validation(1.5), n_trials=40)
    assert outcome.validation_sharpe == 1.5
    assert outcome.haircut_sharpe == pytest.approx(haircut_sharpe(1.5, 731 / 365.25, 40))
    assert outcome.haircut_sharpe < 1.5
    assert outcome.haircut_trials == 40


def test_no_haircut_without_a_trial_count_or_a_sharpe():
    from stonks.app.lab_outcome import haircut_of, outcome_of

    assert outcome_of([], _Validation(1.5)).haircut_sharpe is None
    assert haircut_of(_Validation(float("nan")), 10) is None
    assert haircut_of(_Validation(1.0, days=0), 10) is None
    assert outcome_of([], _Validation(float("nan")), n_trials=5).haircut_trials is None


def test_an_outcome_saved_before_the_haircut_still_reads(run):
    state, run_id = run
    state.execute(
        "INSERT INTO lab_run_results (run_id, result_json, recorded_at) VALUES (?, ?, ?)",
        [run_id, '{"validation_sharpe": 1.1}', "2026-01-01T00:00:00+00:00"],
    )
    loaded = load_outcome(state, run_id)
    assert loaded is not None and loaded.haircut_sharpe is None
