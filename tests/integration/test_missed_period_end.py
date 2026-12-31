"""A strategy with a calendar rhythm trades on the next day its book decides
when nothing decided on the last session of the period: an exchange that is
closed on that day, or a run that never happened."""

from __future__ import annotations

from datetime import date

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.production.halts import clear_halt, trip_halt
from stonks.production.portfolio_runs import PortfolioRun, last_decided, record_run
from stonks.production.tick import TickPlan, TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.quant_momentum import QuantMomentum
from tests.fixtures.governance import seed_status

DAYS = pd.bdate_range("2023-10-02", "2025-01-31")
#: The German exchange has no session on the last days of the year.
GERMAN = DAYS.difference(
    pd.to_datetime(
        ["2023-12-25", "2023-12-26", "2024-01-01", "2024-12-24", "2024-12-25", "2024-12-26"]
        + ["2024-12-31", "2025-01-01"]
    )
)
PARAMS = {
    "formation_bars": 126,
    "top_pct": 0.5,
    "id_keep_pct": 1.0,
    "rebalance_months": "3,6,9,12",
}


def _lake(path, tickers, days) -> DuckDBLake:
    lake = DuckDBLake(path)
    lake.migrate()
    frames = []
    for i, ticker in enumerate(tickers):
        closes = 50.0 * np.exp((0.001 * i + 0.0002) * np.arange(len(days)))
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in days],
                    "open": closes,
                    "high": closes,
                    "low": closes,
                    "close": closes,
                    "adj_close": closes,
                    "volume": 1_000_000,
                }
            )
        )
        lake.con.execute("INSERT INTO instruments (id, asset_class) VALUES (?, 'equity')", [ticker])
    lake.upsert_prices(pd.concat(frames, ignore_index=True))
    return lake


def test_a_backtest_on_an_exchange_closed_on_the_period_end(tmp_path):
    names = ["AAA.XETRA", "BBB.XETRA"]
    lake = _lake(tmp_path / "lake.duckdb", names, GERMAN)
    try:
        broker = SimulatedBroker(Portfolio(cash=100_000.0), slippage_bps=0.0, fee_per_trade=0.0)
        config = BacktestConfig(start=date(2024, 12, 2), end=date(2025, 1, 31), universe=names)
        test = Backtester([QuantMomentum(PARAMS)], broker, lake, config)
        test.run()
    finally:
        lake.close()
    # decided on 2 January, the first session after 31 December
    assert {t for t, q in broker.fetch_portfolio().positions.items() if q > 0} == {"BBB.XETRA"}
    [order] = test.decision_prices
    assert "2025-01-02" in order


@pytest.fixture
def book(tmp_path, state):
    lake = _lake(tmp_path / "lake.duckdb", ["AAA.US", "BBB.US"], DAYS)
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    settings = TickSettings(universe=["AAA.US", "BBB.US"], initial_cash=10_000.0, model_books="all")

    def follow(strategy):
        seed_status(registry, registry.register(strategy, reports=[]), "active")

    def tick(day):
        plan = TickPlan.default(settings)
        return run_tick(state, lake, registry, settings, as_of=day, plan=plan)

    yield follow, tick
    lake.close()


def test_a_run_missed_on_the_month_end_is_made_up_once(book, state):
    """No run on Monday 30 September, for the book that trades and for the
    model book beside it."""
    follow, tick = book
    follow(QuantMomentum(PARAMS))
    days = [date(2024, 9, 26), date(2024, 9, 27), date(2024, 10, 1), date(2024, 10, 2)]
    assert [tick(day).orders_placed for day in days] == [0, 0, 1, 0]
    rows = state.sql("SELECT as_of, ticker FROM shadow_decisions")
    assert [tuple(r) for r in rows] == [("2024-10-01", "BBB.US")]


def test_a_month_end_that_could_not_be_scored_is_made_up(book, state, monkeypatch):
    follow, tick = book
    follow(QuantMomentum(PARAMS))
    tick(date(2024, 9, 27))
    with monkeypatch.context() as patched:

        def broken(self, ticker, as_of, lake):
            raise ValueError("no bars today")

        patched.setattr(QuantMomentum, "estimate_return", broken)
        assert tick(date(2024, 9, 30)).orders_placed == 0
    assert tick(date(2024, 10, 1)).orders_placed == 1
    assert [r["as_of"] for r in state.sql("SELECT as_of FROM shadow_decisions")] == ["2024-10-01"]


def test_an_unscored_month_end_is_made_up_with_several_books(state):
    """The run's summary has another shape then."""
    state.execute(
        "INSERT INTO tick_runs (id, started_at, status, summary_json) VALUES ('t', '2024-09-30',"
        ' \'ok\', \'{"portfolios": {"a": {"reason": "not_scored"}, "b": {}}}\')'
    )
    for pid in ("a", "b"):
        record_run(
            state, PortfolioRun("t", pid, date(2024, 9, 30), "paper", "noop", "2024", "2024")
        )
    assert last_decided(state, "a", date(2024, 10, 1)) is None
    assert last_decided(state, "b", date(2024, 10, 1)) == date(2024, 9, 30)


def test_a_run_under_a_full_stop_does_not_use_up_the_month_end(book, state):
    follow, tick = book
    follow(QuantMomentum(PARAMS))
    tick(date(2024, 9, 27))
    halt, _ = trip_halt(state, "kill", scope="global", halt="all", reason="test", actor="t")
    assert tick(date(2024, 9, 30)).orders_placed == 0
    clear_halt(state, halt.id, actor="t", reason="test")
    assert tick(date(2024, 10, 1)).orders_placed == 1
