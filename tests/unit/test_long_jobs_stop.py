"""Every long job of the options, forecasting and intraday area reports
progress and stops when it is cancelled (REQ-ADV-XC-6): the option ingest,
the forecast skill test and the event backtest. The options backtest has
its own tests (``tests/integration/app/test_options_backtest_ledger.py``)."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import pytest

from stonks.backtest.intraday import IntradayBacktestConfig, IntradayBacktester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.cancel import Cancelled, cancellation
from stonks.core.progress import ProgressTracker, step
from stonks.core.types import Portfolio
from stonks.lab.survival.registry import build_survival_test
from stonks.options.ingest import ingest_option_quotes
from stonks.store.lake import DuckDBLake
from tests.fixtures.forecasting import ArForecaster, ForecastUser, ar_lake
from tests.fixtures.signal_research import dataset_for
from tests.unit.engine.minute_lake import DAYS, TICKERS, MinuteMomentum, minute_lake
from tests.unit.test_options_data_budget import _Metered

UNDERLYINGS = ["AAA.US", "BBB.US", "CCC.US"]


def stop_after(calls: int) -> Callable[[], None]:
    """A cancel that arrives after ``calls`` safe points."""
    seen = iter(range(calls))

    def check() -> None:
        if next(seen, None) is None:
            raise Cancelled("stopped")

    return check


def steps(tracker: ProgressTracker) -> dict[str, dict]:
    out: dict[str, dict] = {}

    def walk(node: dict) -> None:
        out[node["key"]] = node
        for child in node["children"]:
            walk(child)

    walk(tracker.snapshot()["root"])
    return out


@pytest.fixture
def lake(tmp_path):
    with DuckDBLake(tmp_path / "lake.duckdb") as lk:
        lk.migrate()
        yield lk


def test_the_option_ingest_counts_its_underlyings(lake):
    tracker = ProgressTracker()
    with step("job", "Job", tracker=tracker):
        done = ingest_option_quotes(_Metered(), lake, UNDERLYINGS, since=date(2026, 1, 1))
    assert done.status == "ok"
    fetch = steps(tracker)["fetch"]
    assert (fetch["status"], fetch["total"], fetch["unit"]) == ("done", 3, "ticker")


def test_a_cancelled_option_ingest_keeps_what_it_stored_and_says_so(lake):
    source = _Metered()
    with cancellation(stop_after(1)), pytest.raises(Cancelled):
        ingest_option_quotes(source, lake, UNDERLYINGS, since=date(2026, 1, 1))
    row = lake.sql("SELECT status, tickers_ok, error FROM ingest_runs").iloc[0]
    assert (row["status"], row["tickers_ok"], row["error"]) == ("cancelled", 1, "cancelled")


def test_the_forecast_skill_test_reports_and_stops():
    tickers = [f"F{i:02d}" for i in range(3)]
    lk = ar_lake(":memory:", tickers, periods=400)
    skill = build_survival_test("forecast_skill", {"horizon": 1, "every_bars": 5})
    data = dataset_for(lk, tickers)
    tracker = ProgressTracker()
    with step("job", "Job", tracker=tracker):
        skill.run(ForecastUser(ArForecaster(phi=0.5)), data)
    seen = steps(tracker)
    assert seen["windows"]["total"] == 3
    assert {"predict_random_walk", "predict_ets", "predict_theta"} <= set(seen)
    model = ArForecaster(phi=0.5)
    with cancellation(stop_after(3)), pytest.raises(Cancelled):
        skill.run(ForecastUser(model), data)
    assert model.calls == 0  # it stopped while reading, long before the end
    lk.close()


def test_the_event_backtest_reports_its_days_and_stops_within_a_bar():
    lk = minute_lake()

    def backtester() -> IntradayBacktester:
        return IntradayBacktester(
            [MinuteMomentum({"lookback": 10})],
            SimulatedBroker(Portfolio(cash=100_000.0)),
            lk,
            IntradayBacktestConfig(start=DAYS[0], end=DAYS[-1], universe=TICKERS),
        )

    tracker = ProgressTracker()
    with step("job", "Job", tracker=tracker):
        backtester().run()
    simulated = steps(tracker)["simulate"]
    assert simulated["status"] == "done"
    assert simulated["total"] == (DAYS[-1] - DAYS[0]).days + 1
    stopped = backtester()
    with cancellation(stop_after(5)), pytest.raises(Cancelled):
        stopped.run()
    assert len(stopped._equity) == 5
    lk.close()
