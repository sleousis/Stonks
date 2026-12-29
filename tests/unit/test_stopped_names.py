"""A name that stopped trading (taken over, delisted, halted) keeps its last
prices in the lake for ever. No strategy that picks among names may score
those frozen prices, or the dead name blocks every live one."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.types import Portfolio
from stonks.lab.catalog import strategy_catalog
from stonks.store.lake import DuckDBLake
from stonks.strategies._common import (
    MAX_STALENESS_DAYS,
    BarCache,
    is_fresh,
    is_recent,
    oldest_fresh_stamp,
)
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.examples.rsi2_reversion import Rsi2Reversion

DAYS = pd.bdate_range("2023-01-02", periods=420)
STOP = 380  # bars of the names that stop
LAST = DAYS[-1].date()
FINAL_BAR = DAYS[STOP - 1].date()
#: ``UP`` rose fastest of all, ``DIP`` did too and then dipped on its last
#: days: between them they are what every kind of rule here wants to buy.
DEAD = ("DIP.US", "UP.US")
UNIVERSE = ["A.US", "B.US", *DEAD]


def _closes() -> dict[str, np.ndarray]:
    rng = np.random.default_rng(3)
    out = {
        t: 50.0 * np.exp(np.cumsum(rng.normal(0.001, 0.01, len(DAYS)))) for t in ("A.US", "B.US")
    }
    up = 50.0 * np.exp(np.cumsum(0.004 + rng.normal(0.0, 0.002, STOP)))
    dip = up.copy()
    dip[-3:] *= [0.99, 0.975, 0.96]
    return {**out, "UP.US": up, "DIP.US": dip}


def _build_lake(*, delisted: bool = False) -> DuckDBLake:
    lake = DuckDBLake(Path(":memory:"))
    lake.migrate()
    frames = []
    for ticker, closes in _closes().items():
        frames.append(
            pd.DataFrame(
                {
                    "ticker": ticker,
                    "date": [d.date() for d in DAYS[: len(closes)]],
                    "open": closes,
                    "high": closes,
                    "low": closes,
                    "close": closes,
                    "adj_close": closes,
                    "volume": 1_000_000.0,
                }
            )
        )
        gone = delisted and ticker in DEAD
        lake.con.execute(
            "INSERT INTO instruments (id, asset_class, is_delisted, delisted_date)"
            " VALUES (?, 'equity', ?, ?)",
            [ticker, gone, FINAL_BAR if gone else None],
        )
    lake.upsert_prices(pd.concat(frames, ignore_index=True))
    return lake


@pytest.fixture(scope="module")
def lake():
    lake = _build_lake()
    yield lake
    lake.close()


def _pickers() -> list[str]:
    """Every strategy that chooses among names: one without a ``ticker`` of
    its own."""
    return sorted(
        name
        for name, cls in strategy_catalog().items()
        if "ticker" not in {s.name for s in cls.parameter_spec()}
    )


@pytest.mark.parametrize("name", _pickers())
def test_no_strategy_that_picks_scores_a_name_that_stopped(name, lake):
    cls = strategy_catalog()[name]
    params = {}
    if "universe" in {s.name for s in cls.parameter_spec()}:
        params["universe"] = ",".join(UNIVERSE)
    strategy = cls(params)
    assert {t: strategy.estimate_return(t, LAST, lake) for t in DEAD} == dict.fromkeys(DEAD)


@pytest.mark.parametrize("cls", [Momentum, Rsi2Reversion])
def test_the_score_ends_when_the_prices_do(cls, lake):
    """Scored to its last bar and over a long weekend after it, then gone,
    while the names that still trade are untouched."""
    strategy = cls({})
    limit = FINAL_BAR + timedelta(days=MAX_STALENESS_DAYS + 1)
    assert strategy.estimate_return("DIP.US", FINAL_BAR, lake) is not None
    assert strategy.estimate_return("DIP.US", limit, lake) is not None
    assert strategy.estimate_return("DIP.US", limit + timedelta(days=1), lake) is None
    assert strategy.extract_features("DIP.US", limit + timedelta(days=1), lake).values == {}
    assert strategy.extract_features("A.US", LAST, lake).values != {}


def test_one_rule_says_when_a_last_bar_is_too_old(lake):
    as_of = date(2024, 3, 1)
    floor = oldest_fresh_stamp(as_of)
    assert is_recent(floor, as_of)
    assert not is_recent(floor - timedelta(days=1), as_of)
    assert is_recent(as_of - timedelta(days=3), as_of, max_days=2)
    assert not is_recent(as_of - timedelta(days=4), as_of, max_days=2)
    cache = BarCache(lake)
    assert is_fresh(cache, "A.US", LAST)
    assert not is_fresh(cache, "UP.US", LAST)
    assert not is_fresh(cache, "NONE.US", LAST)


# ---- momentum: the block, the fast path and the book ----------------------------

PARAMS = {"lookback_days": 60, "skip_days": 21, "threshold": 0.0}


def test_the_block_drops_a_stopped_name_on_the_same_day(lake):
    strategy = Momentum(PARAMS)
    stamps = [d.to_pydatetime() for d in DAYS[STOP - 5 :]]
    block = strategy.score_block(UNIVERSE, stamps, lake)
    assert block is not None
    for ticker in UNIVERSE:
        one = [strategy.estimate_return(ticker, s, lake) for s in stamps]
        many = [None if np.isnan(v) else v for v in block[ticker]]
        assert [v is None for v in many] == [v is None for v in one], ticker
    assert np.isnan(block["UP.US"][-1]) and not np.isnan(block["UP.US"][0])


def test_the_fast_path_leaves_a_stopped_name(lake):
    table = pd.DataFrame({t: pd.Series(c, index=DAYS[: len(c)]) for t, c in _closes().items()})
    weights = Momentum.target_positions(table, PARAMS)
    held = weights[list(DEAD)].sum(axis=1)
    gone = pd.Timestamp(FINAL_BAR + timedelta(days=MAX_STALENESS_DAYS + 1)) < DAYS
    assert held.iloc[STOP - 1] == 1.0
    assert (held[gone] == 0.0).all()
    assert weights.iloc[-1].sum() == 1.0


def test_buys_the_best_pick_that_has_a_price():
    picks = [(0.5, "GONE.US"), (0.2, "A.US"), (0.1, "B.US")]
    prices = {"A.US": 10.0, "B.US": 10.0}
    (order,) = Momentum({}).decide(picks, Portfolio(cash=1_000.0), prices, LAST)
    assert (order.side, order.ticker, order.quantity) == ("buy", "A.US", 100.0)


def test_a_held_best_pick_without_a_price_is_kept_and_nothing_is_added():
    picks = [(0.5, "GONE.US"), (0.2, "A.US")]
    book = Portfolio(cash=1_000.0, positions={"GONE.US": 5.0})
    assert Momentum({}).decide(picks, book, {"A.US": 10.0}, LAST) == []


@pytest.mark.parametrize("block", [False, True])
def test_a_delisted_favourite_does_not_keep_the_book_in_cash(block):
    """The dead name is settled, and the money goes to a live one."""
    lake = _build_lake(delisted=True)
    try:
        config = BacktestConfig(
            start=DAYS[100].date(), end=LAST, universe=UNIVERSE, block_scoring=block
        )
        broker = SimulatedBroker(Portfolio(cash=10_000.0))
        Backtester([Momentum(PARAMS)], broker, lake, config).run()
        held = {t for t, q in broker.fetch_portfolio().positions.items() if q > 0}
        assert held and held <= {"A.US", "B.US"}
    finally:
        lake.close()
