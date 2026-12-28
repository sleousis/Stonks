"""REQ-LEAD-LIVE-7: a live price never changes a daily close, a daily signal,
a tax figure or a stored end-of-day return.

Two identical installs run the same daily trading runs. One streams wild
live prices all day, writes their minutes and rolls them up to coarser bars
as the daily jobs do. Every order, fill, signal, snapshot and tax row must be
the same."""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta

import pytest

from stonks.accounts.default_book import ensure_default_subscription
from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.app.tax import TaxService
from stonks.config import LakeConfig, Settings, StateConfig
from stonks.core.interval import Interval
from stonks.core.protocols import SurvivalReport
from stonks.core.stream import StreamBar, TradeTick
from stonks.production.tick import TickSettings, load_tick_plan, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.examples.buy_and_hold import BuyAndHold
from stonks.strategies.examples.momentum import Momentum
from stonks.streaming.feed import LivePriceBoard
from stonks.streaming.writer import BarWriter
from tests.fixtures.governance import seed_status

UNIVERSE = ["UP.US", "FLAT.US", "DOWN.US"]
DAYS = [date(2026, 3, 16), date(2026, 3, 18), date(2026, 3, 20), date(2026, 3, 24)]
#: Where the lake's daily bars end: the stream runs into the days after too.
LAST = date(2026, 4, 1)

KEPT = {
    "orders": "SELECT client_id, strategy_id, ticker, side, quantity, status, decision_price"
    " FROM orders ORDER BY client_id",
    "fills": "SELECT order_client_id, ticker, quantity, price, fee FROM fills ORDER BY id",
    "returns": "SELECT as_of, cash, positions_json, total_value FROM portfolio_snapshots ORDER BY id",
}


def install(root):
    state = SqliteState(root / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=root / "artifacts")
    reports = [SurvivalReport(test_id="oos", passed=True, metrics={})]
    for sid, strategy in {
        "mom": Momentum({"lookback_days": 5, "threshold": 0.0, "allocation": 0.5}),
        "bh": BuyAndHold({"ticker": "UP.US", "allocation": 0.4}),
    }.items():
        registry.register(strategy, reports=reports, strategy_id=sid)
        seed_status(registry, sid, "active")
        ensure_default_subscription(state, sid)
    return state, registry


def stream_the_day(lake: DuckDBLake, day: date) -> None:
    """A day of streamed minutes at prices far from the closes, rolled up."""
    opened = datetime.combine(day, time(13, 30), UTC)
    board = LivePriceBoard()
    writer = BarWriter(lake.bar_store)
    for i, ticker in enumerate(UNIVERSE):
        wild = 1000.0 * (i + 1)
        board.on_event(TradeTick(ticker, opened, wild, 1, "eodhd"))
        writer.add(
            [
                StreamBar(
                    ticker,
                    opened + timedelta(minutes=n),
                    Interval.MIN_1,
                    wild,
                    wild + 9,
                    wild - 9,
                    wild + n % 7,
                    100,
                    "eodhd",
                    False,
                    "venue",
                )
                for n in range(120)
            ]
        )
    writer.flush()
    for ticker in UNIVERSE:
        for target in (Interval.HOUR_1, Interval.HOUR_4, Interval.DAY_1):
            lake.aggregate_bars(ticker, Interval.MIN_1, target)


@pytest.fixture
def twin(lake_trending, tmp_path):
    """A second lake with the same daily bars."""
    path = tmp_path / "streamed.duckdb"
    lake_trending.export_database(path)
    lake = DuckDBLake(path)
    yield lake
    lake.close()


def gains(root, lake) -> list[dict]:
    """The rows of the year's tax file."""
    settings = Settings(
        lake=LakeConfig(path=lake.path), state=StateConfig(path=root / "state.sqlite")
    )
    return TaxService(AppContext(settings)).gains_list(DEFAULT_PORTFOLIO_ID, 2026)


def daily(lake) -> list[dict]:
    return lake.sql(
        "SELECT ticker, date, open, high, low, close, adj_close, volume FROM prices"
        " ORDER BY ticker, date"
    ).to_dict("records")


def test_the_daily_run_gives_the_same_orders_with_and_without_the_stream(
    tmp_path, lake_trending, twin
):
    settings = TickSettings(universe=UNIVERSE, initial_cash=10_000.0)
    results = {}
    for name, lake in (("plain", lake_trending), ("streamed", twin)):
        state, registry = install(tmp_path / name)
        runs = []
        for day in DAYS:
            if name == "streamed":
                stream_the_day(lake, day)
            if day == DAYS[-1]:  # the book sells what it held: a tax figure
                seed_status(registry, "bh", "retired")
            out = run_tick(
                state, lake, registry, settings, as_of=day, plan=load_tick_plan(state, settings)
            )
            runs.append((out.status, out.winner_strategy_id, out.orders_placed, out.fills))
        if name == "streamed":  # days the lake has no daily bar for yet
            stream_the_day(lake, LAST + timedelta(days=1))
        results[name] = {
            "runs": runs,
            "daily": daily(lake),
            "gains": gains(tmp_path / name, lake),
            **{k: [tuple(r) for r in state.sql(q)] for k, q in KEPT.items()},
        }
        state.close()
    assert results["streamed"] == results["plain"]
    assert results["plain"]["fills"] and results["plain"]["gains"], "the scenario must sell"
    streamed = twin.sql("SELECT count(*) AS n FROM bars WHERE interval = '1m'").to_dict("records")
    assert streamed == [{"n": 120 * len(UNIVERSE) * (len(DAYS) + 1)}]


@pytest.mark.parametrize("backend", ["duckdb", "parquet"])
def test_a_streamed_minute_becomes_no_coarser_bar_before_the_final_ones(tmp_path, backend):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=backend)
    lake.migrate()
    try:
        stream_the_day(lake, LAST)
        rows = lake.sql("SELECT DISTINCT interval FROM bars").to_dict("records")
        assert rows == [{"interval": "1m"}]
    finally:
        lake.close()


def test_a_day_without_streamed_minutes_still_rolls_up(tmp_path):
    import pandas as pd

    lake = DuckDBLake(tmp_path / "lake.duckdb")
    lake.migrate()
    try:
        yesterday = datetime.combine(LAST - timedelta(days=1), time(13, 30))
        rows = [
            {
                "ticker": "UP.US",
                "timestamp": yesterday + timedelta(minutes=n),
                "open": 10.0,
                "high": 11.0,
                "low": 9.0,
                "close": 10.0 + n / 100,
                "adj_close": 10.0 + n / 100,
                "volume": 5,
            }
            for n in range(60)
        ]
        lake.upsert_bars(pd.DataFrame(rows), Interval.MIN_1)
        stream_the_day(lake, LAST)
        days = lake.sql("SELECT date, close FROM prices WHERE ticker = 'UP.US'").to_dict("records")
        assert len(days) == 1 and days[0]["close"] == pytest.approx(10.59)
    finally:
        lake.close()
