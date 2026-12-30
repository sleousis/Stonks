"""A rule strategy's stops count from the price of the real buy, whoever asks.

A backtest keeps one strategy instance for the whole run. The trading run
loads a new one every day. Both must trade the same, so what a stop needs
(the entry price and the highest close since) comes from the book's fills and
the stored bars, never from the memory of one instance (REQ-FLOW-BLOCK-18).
"""

from __future__ import annotations

import json
from collections.abc import Iterator
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.backtest.costs import CostModelSettings
from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.entries import PositionEntry
from stonks.core.protocols import SurvivalReport
from stonks.core.types import Portfolio
from stonks.ingest.pipeline import _rows_to_df
from stonks.ingest.schemas import TickerProfile
from stonks.production.risk import RiskPolicy
from stonks.production.tick import TickPlan, TickSettings, run_tick
from stonks.registry.store import StrategyRegistry
from stonks.sandbox import SandboxSettings, SubprocessSandbox
from stonks.sandbox.strategy import sandboxed_strategy_class
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules import TEMPLATES
from tests.fixtures.fresh_strategy import FreshEachBar
from tests.fixtures.governance import seed_status
from tests.integration.test_template_trades import build_stored_bars

TICKERS = [f"P{i}.US" for i in range(4)]
START, END = date(2025, 6, 2), date(2025, 11, 28)


def _ind(name: str) -> dict:
    return {"type": "indicator", "id": name}


def _spec(risk: dict[str, Any]) -> dict[str, Any]:
    """Hold what closes above its 30 day average, at most two names."""
    return {
        "version": 1,
        "name": "Above the average, with a stop",
        "interval": "1d",
        "universe": {"asset_classes": ["equity"]},
        "indicators": [
            {"id": "close", "kind": "close"},
            {"id": "avg", "kind": "sma", "period": 30},
            {"id": "roc", "kind": "roc", "period": 10},
        ],
        "entry": {"type": "compare", "left": _ind("close"), "op": ">", "right": _ind("avg")},
        "exit_when_entry_false": False,
        "rank": {"by": "roc", "order": "desc"},
        "sizing": {"max_positions": 2, "allocation": 0.9},
        "risk": risk,
    }


def _own_size(own: dict[str, Any]) -> dict[str, Any]:
    spec = _spec({"stop_loss_pct": 0.05})
    spec["sizing"] |= {"own": {"cap": 0.5, **own}}
    if own["kind"] == "score":
        spec["indicators"].append({"id": "place", "kind": "score", "of": "roc", "how": "place"})
    return spec


SPECS = {
    "stop_loss": _spec({"stop_loss_pct": 0.04}),
    "take_profit": _spec({"stop_loss_pct": 0.05, "take_profit_pct": 0.06}),
    "trailing": _spec({"trailing_stop_atr_multiple": 2.0, "trailing_stop_period": 10}),
    "trailing_vol": _spec({"trailing_stop_vol_multiple": 0.25, "trailing_stop_period": 15}),
    # sizes the strategy works out for one portfolio (REQ-FLOW-BLOCK-8)
    "size_volatility": _own_size({"kind": "volatility", "swing": 0.03, "period": 15}),
    "size_stop": _own_size({"kind": "stop", "risk": 0.02}),
    "size_score": _own_size({"kind": "score", "by": "place"}),
}


@pytest.fixture(scope="module")
def lake(tmp_path_factory) -> Iterator[DuckDBLake]:
    """Four restless stocks. One splits 4:1 and one pays a large dividend in
    the middle of the window."""
    lake = DuckDBLake(tmp_path_factory.mktemp("lake") / "lake.duckdb")
    lake.migrate()
    dates = pd.bdate_range("2025-01-02", "2025-12-31")
    split_on, dividend_on = date(2025, 8, 12), date(2025, 9, 16)
    for i, ticker in enumerate(TICKERS):
        rng = np.random.default_rng(40 + i)
        moves = rng.normal(0.001, 0.019, len(dates))
        true = 120.0 * np.exp(np.cumsum(moves))
        gap = 1.0 + rng.normal(0.0, 0.004, len(dates))
        frame = pd.DataFrame({"ticker": ticker, "date": dates.date, "close": true})
        if ticker == "P1.US":  # quoted before its split at four times the price
            frame.loc[frame["date"] < split_on, "close"] *= 4.0
        if ticker == "P2.US":  # a dividend of 5 comes off the price
            frame.loc[frame["date"] < dividend_on, "close"] += 5.0
        frame["open"] = frame["close"] * gap
        frame["high"] = frame[["open", "close"]].max(axis=1) * 1.006
        frame["low"] = frame[["open", "close"]].min(axis=1) * 0.994
        frame["adj_close"] = true
        frame["volume"] = 500_000.0
        lake.upsert_prices(frame)
    lake.upsert_stock_splits(pd.DataFrame([{"ticker": "P1.US", "date": split_on, "ratio": 4.0}]))
    lake.upsert_dividends(
        pd.DataFrame(
            [
                {
                    "ticker": "P2.US",
                    "ex_date": dividend_on,
                    "amount": 5.0,
                    "currency": "USD",
                    "pay_date": None,
                    "record_date": None,
                    "declaration_date": None,
                }
            ]
        )
    )
    lake.upsert_instrument_profile(
        _rows_to_df([TickerProfile(id=t, asset_class="equity") for t in TICKERS])
    )
    yield lake
    lake.close()


def _backtest(
    lake: DuckDBLake,
    strategy: Any,
    universe: list[str],
    start: date,
    end: date,
    construction: str | None = "single_winner",
) -> list[tuple]:
    broker = SimulatedBroker(
        portfolio=Portfolio(cash=100_000.0), cost_model=CostModelSettings.realistic().build()
    )
    Backtester(
        strategies=[strategy],
        broker=broker,
        lake=lake,
        config=BacktestConfig(
            start=start,
            end=end,
            universe=universe,
            construction=construction,
            risk=RiskPolicy() if construction else None,
        ),
    ).run()
    return [_row(f.filled_at.date(), f.ticker, f.side, f.quantity, f.price) for f in broker.fills]


def _row(day: date, ticker: str, side: str, quantity: float, price: float) -> tuple:
    return (day, ticker, side, round(quantity, 6), round(price, 6))


def _days(lake: DuckDBLake) -> list[date]:
    frame = lake.sql(
        "SELECT DISTINCT date FROM prices WHERE date BETWEEN ? AND ? ORDER BY date", [START, END]
    )
    return [pd.Timestamp(d).date() for d in frame["date"]]


def _ticks(
    lake: DuckDBLake,
    tmp_path: Any,
    spec: dict[str, Any],
    status: str,
    *,
    days: list[date] | None = None,
    held: dict[str, float] | None = None,
) -> SqliteState:
    """A paper install that trades ``spec`` on ``days`` (every day of the
    window by default). ``held``: shares it starts with, bought elsewhere."""
    state = SqliteState(tmp_path / "state.sqlite")
    state.migrate()
    registry = StrategyRegistry(state=state, artifacts_dir=tmp_path / "artifacts")
    sid = registry.register(
        RuleStrategy({"spec": spec}),
        reports=[SurvivalReport(test_id="oos", passed=True, metrics={})],
    )
    seed_status(registry, sid, status)
    settings = TickSettings(
        universe=TICKERS,
        initial_cash=100_000.0,
        costs=CostModelSettings.realistic(),
        risk=RiskPolicy(),
        shadow_enabled=status == "shadow",
        paper_fills="next_open",
    )
    if held is not None:
        state.execute(
            "INSERT INTO portfolio_snapshots (portfolio_id, as_of, taken_at, cash,"
            " positions_json, total_value) VALUES (?, ?, ?, 1000.0, ?, 1000.0)",
            [DEFAULT_PORTFOLIO_ID, str(START), f"{START}T21:00:00+00:00", json.dumps(held)],
        )
    for day in days or _days(lake):
        run_tick(state, lake, registry, settings, as_of=day, plan=TickPlan.default(settings))
    return state


@pytest.mark.parametrize("construction", [None, "single_winner"])
@pytest.mark.parametrize("name", list(SPECS))
def test_a_fresh_instance_each_day_trades_like_one_that_never_stopped(lake, name, construction):
    kept = _backtest(lake, RuleStrategy({"spec": SPECS[name]}), TICKERS, START, END, construction)
    fresh = _backtest(lake, FreshEachBar(SPECS[name]), TICKERS, START, END, construction)
    assert len(kept) >= 10, "the stops must sell and the rule must buy again"
    assert fresh == kept


@pytest.mark.parametrize("name", list(SPECS))
def test_the_paper_tick_stops_where_the_backtest_does(lake, tmp_path, name):
    expected = _backtest(lake, RuleStrategy({"spec": SPECS[name]}), TICKERS, START, END)
    state = _ticks(lake, tmp_path, SPECS[name], "active")
    rows = state.sql(
        "SELECT f.filled_at AS day, f.ticker, o.side, f.quantity, f.price FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id ORDER BY f.id"
    )
    got = [
        _row(date.fromisoformat(r["day"][:10]), r["ticker"], r["side"], r["quantity"], r["price"])
        for r in rows
    ]
    state.close()
    assert got == expected


@pytest.mark.parametrize("name", ["stop_loss", "trailing"])
def test_a_model_book_stops_where_the_backtest_does(lake, tmp_path, name):
    expected = _backtest(lake, RuleStrategy({"spec": SPECS[name]}), TICKERS, START, END)
    state = _ticks(lake, tmp_path, SPECS[name], "shadow")
    rows = state.sql(
        "SELECT filled_on AS day, ticker, side, quantity, price FROM shadow_decisions"
        " WHERE status = 'filled' ORDER BY filled_on, id"
    )
    got = [
        _row(date.fromisoformat(r["day"][:10]), r["ticker"], r["side"], r["quantity"], r["price"])
        for r in rows
    ]
    state.close()
    assert got == expected


def test_a_holding_no_fill_explains_is_named_in_the_run_summary(lake, tmp_path):
    """Shares that came from elsewhere: nobody knows what they cost."""
    day = _days(lake)[1]
    state = _ticks(lake, tmp_path, SPECS["stop_loss"], "active", days=[day], held={"P0.US": 5.0})
    (row,) = state.sql("SELECT status, summary_json FROM tick_runs")
    state.close()
    summary = json.loads(row["summary_json"])
    assert row["status"] == "ok", summary
    assert summary["entry_price_unknown"] == ["P0.US"]


def test_a_code_strategy_built_on_the_rules_stops_from_the_price_paid(lake, tmp_path):
    """A person's code runs in its own process, which gets the price too."""
    file = tmp_path / "mine_1.py"
    file.write_text(
        "from stonks.strategies.rule_based import RuleStrategy\n\n\n"
        "class Mine(RuleStrategy):\n    id = 'mine'\n",
        encoding="utf-8",
    )
    code = sandboxed_strategy_class(
        SubprocessSandbox(SandboxSettings()), file, "stonks_user_strategies.mine_1"
    )
    day = datetime(2025, 9, 1)
    try:
        # a new instance, as in each day's run
        orders = [
            code({"spec": SPECS["stop_loss"]}).decide(
                [],
                Portfolio(0.0, {"P0.US": 1.0}, {"P0.US": PositionEntry(paid, day)}),
                {"P0.US": 100.0},
                day,
            )
            for paid in (103.0, 106.0)
        ]
    finally:
        code._host.session.close()
    assert [[o.side for o in placed] for placed in orders] == [[], ["sell"]]


@pytest.fixture(scope="module")
def stored_bars(tmp_path_factory) -> Iterator[DuckDBLake]:
    lake = build_stored_bars(tmp_path_factory.mktemp("bars") / "lake.duckdb")
    yield lake
    lake.close()


@pytest.mark.parametrize("template_id", list(TEMPLATES))
def test_each_template_trades_the_same_with_a_fresh_instance_each_day(stored_bars, template_id):
    spec = TEMPLATES[template_id].spec
    universe = [f"T{i:02d}.US" for i in range(8)]
    window = (date(2023, 3, 1), date(2023, 12, 29))
    kept = _backtest(stored_bars, RuleStrategy({"spec": spec}), universe, *window)
    fresh = _backtest(stored_bars, FreshEachBar(spec), universe, *window)
    assert kept, template_id
    assert fresh == kept
