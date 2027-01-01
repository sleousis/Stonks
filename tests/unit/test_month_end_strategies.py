"""A strategy that rebalances at the end of a month ranks on that session and
answers the same until the next one, so a book that sizes from the scores and
never asks ``decide`` keeps the strategy's rhythm."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.features.rhythm import last_month_end
from stonks.lab.catalog import strategy_catalog
from stonks.store.pit import PitSession
from stonks.strategies._common import MAX_STALENESS_DAYS, decision_interval
from stonks.strategies.examples._cross_section import REBALANCE_MONTHS
from stonks.strategies.examples.factor_strategy import FactorStrategy
from stonks.strategies.examples.ls_momentum import LongShortMomentum
from stonks.strategies.examples.quant_momentum import QuantMomentum
from tests.unit.nt888_helpers import make_lake, write_bars

DAYS = pd.bdate_range("2023-01-02", "2024-12-31")
NAMES = [f"T{i:02d}.US" for i in range(24)]
QUARTERLY = "3,6,9,12"
ANCHOR = date(2024, 6, 28)
#: The strongest name at the anchor, whose prices stop three weeks later.
STOPS, LAST_BAR = "GONE.US", date(2024, 7, 19)

STRATEGIES: dict[str, tuple[type, dict[str, Any]]] = {
    "quant_momentum": (QuantMomentum, {"formation_bars": 126, "top_pct": 0.3}),
    "ls_momentum": (LongShortMomentum, {"formation_bars": 126, "short_mode": "short"}),
    "factor": (FactorStrategy, {"factor": "mom_6_1", "sell_pct": 0.5}),
}


def _series(future: float = 1.0) -> dict[str, tuple[pd.DatetimeIndex, np.ndarray]]:
    rng = np.random.default_rng(7)
    out = {}
    for name in NAMES:
        closes = 50.0 * np.exp(np.cumsum(rng.normal(0.0002, 0.02, len(DAYS))))
        out[name] = (DAYS, np.where(pd.Timestamp(ANCHOR) < DAYS, closes * future, closes))
    alive = DAYS[pd.Timestamp(LAST_BAR) >= DAYS]
    out[STOPS] = (alive, 20.0 * np.exp(0.01 * np.arange(len(alive))))
    return out


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = make_lake(tmp_path_factory.mktemp("anchor") / "lake.duckdb")
    for name, (days, closes) in _series().items():
        write_bars(db, name, days, closes)
    yield db
    db.close()


def _strategy(name: str, **params: Any) -> Any:
    cls, own = STRATEGIES[name]
    return cls({"rebalance_months": QUARTERLY, **own, **params})


def _scores(strategy: Any, lake: Any, day: date | datetime, **view: Any) -> dict[str, float]:
    source = lake
    if view:
        names = [*NAMES, STOPS]
        source = PitSession(lake, listed=names).at(day, **view)
    got = {t: strategy.estimate_return(t, day, source) for t in [*NAMES, STOPS]}
    return {t: r for t, r in got.items() if r is not None}


@pytest.mark.parametrize("pit", [True, False])
@pytest.mark.parametrize("name", STRATEGIES)
def test_the_ranking_of_the_period_end_stands_until_the_next(lake, name, pit):
    view = {"decision_interval": Interval.DAY_1} if pit else {}
    strategy = _strategy(name)
    at_anchor = _scores(strategy, lake, ANCHOR, **view)
    assert at_anchor
    for day in (date(2024, 7, 1), LAST_BAR, date(2024, 8, 30), date(2024, 9, 27)):
        later = _scores(_strategy(name), lake, day, **view)
        gone = {STOPS} if day > LAST_BAR else set()
        assert later == {t: r for t, r in at_anchor.items() if t not in gone}, day
    assert _scores(strategy, lake, date(2024, 9, 30), **view) != at_anchor


@pytest.mark.parametrize("name", ["quant_momentum", "factor"])
def test_a_name_that_stops_trading_between_two_rebalances_loses_its_score(lake, name):
    strategy = _strategy(name)
    limit = LAST_BAR + timedelta(days=MAX_STALENESS_DAYS + 1)
    assert strategy.estimate_return(STOPS, limit, lake) is not None
    assert strategy.estimate_return(STOPS, limit + timedelta(days=1), lake) is None


def test_a_name_that_stops_trading_between_two_rebalances_leaves_the_sell_band(lake):
    """The band keeps a held name in the book, so it must not keep a dead one."""
    strategy = _strategy("factor", top_pct=0.05, sell_pct=0.8)
    limit = LAST_BAR + timedelta(days=MAX_STALENESS_DAYS + 1)
    strategy.estimate_return(NAMES[0], limit, lake)
    band = strategy.band_scores(limit)
    assert STOPS in band and len(band) > 2
    dead = limit + timedelta(days=1)
    strategy.estimate_return(NAMES[0], dead, lake)
    assert strategy.band_scores(dead) == {t: r for t, r in band.items() if t != STOPS}


@pytest.mark.parametrize("months", [REBALANCE_MONTHS[0], QUARTERLY, "12"])
@pytest.mark.parametrize("name", STRATEGIES)
def test_the_declared_history_covers_the_ranking_held_on_any_day(tmp_path, name, months):
    """The lab fetches this many bars before a test starts: with too few the
    book stays empty until the next rebalance."""
    strategy = _strategy(name, rebalance_months=months)
    day = pd.Timestamp(last_month_end(date(2025, 3, 31), strategy.months)) - pd.Timedelta(days=1)
    days = pd.bdate_range(end=day, periods=strategy.required_history_bars)
    short = make_lake(tmp_path / "short.duckdb")
    try:
        for name_, (_, closes) in _series().items():
            write_bars(short, name_, days, np.resize(closes, len(days)))
        assert _scores(strategy, short, day.date())
    finally:
        short.close()


@pytest.mark.parametrize("name", STRATEGIES)
def test_prices_after_the_period_end_never_change_its_ranking(lake, tmp_path, name):
    other = make_lake(tmp_path / "future.duckdb")
    try:
        for ticker, (days, closes) in _series(future=0.2).items():
            write_bars(other, ticker, days, closes)
        day = date(2024, 7, 15)
        assert _scores(_strategy(name), other, day) == _scores(_strategy(name), lake, day)
    finally:
        other.close()


@pytest.mark.parametrize("name", STRATEGIES)
def test_during_the_last_session_the_newest_closed_day_counts(lake, name):
    """The day's own bar is not complete yet, and the ranking of the quarter
    before is too old to rebalance on."""
    noon = datetime(2024, 6, 28, 12)
    before = _strategy(name, rebalance_months=REBALANCE_MONTHS[0])
    with decision_interval(Interval.HOUR_1):
        live = _scores(_strategy(name), lake, noon, decision_interval=Interval.HOUR_1)
        day_after = _scores(_strategy(name), lake, datetime(2024, 7, 1, 12))
    expected = before.score_universe([*NAMES, STOPS], date(2024, 6, 27), lake)
    assert live == pytest.approx(expected)
    assert day_after == _scores(_strategy(name), lake, ANCHOR)


def _name_changes(lake: Any, strategy: Any) -> set[date]:
    """The days on which a backtest that sizes from the scores took a name it
    did not hold or left one."""
    config = BacktestConfig(
        start=date(2024, 1, 2),
        end=date(2024, 12, 31),
        universe=NAMES,
        construction="equal_weight_top_n",
    )
    broker = SimulatedBroker(Portfolio(cash=1_000_000.0), slippage_bps=0.0, fee_per_trade=0.0)
    Backtester([strategy], broker, lake, config).run()
    held = dict.fromkeys(NAMES, 0.0)
    days: set[date] = set()
    for fill in broker.fills:
        before = held[fill.ticker]
        after = before + (fill.quantity if fill.side == "buy" else -fill.quantity)
        if (before > 1e-6) != (after > 1e-6):
            days.add(fill.filled_at.date())
        held[fill.ticker] = after
    return days


@pytest.mark.parametrize("name", STRATEGIES)
def test_a_book_sized_from_the_scores_changes_names_once_a_quarter(lake, name):
    days = _name_changes(lake, _strategy(name))
    # filled at the open after the last session of each quarter, and on the
    # first day of the test, which joins the quarter already running. The
    # fake bars have one on Good Friday, 29 March
    allowed = {date(2024, 1, 3), date(2024, 3, 29), date(2024, 7, 1), date(2024, 10, 1)}
    assert days and days <= allowed


def test_the_strategies_offer_the_same_months():
    for name in ("factor", "learning_ranker", "ls_momentum", "quant_momentum"):
        [months] = [
            s for s in strategy_catalog()[name].parameter_spec() if s.name == "rebalance_months"
        ]
        assert set(months.bounds) == set(REBALANCE_MONTHS), name


def test_the_newest_period_end_on_or_before_a_day():
    months = frozenset({3, 6})
    assert last_month_end(date(2024, 6, 28), months) == date(2024, 6, 28)
    assert last_month_end(date(2024, 6, 27), months) == date(2024, 3, 28)
    assert last_month_end(date(2024, 2, 1), months) == date(2023, 6, 30)
    for bad in (frozenset(), frozenset({13})):
        with pytest.raises(ValueError, match="rebalance month"):
            last_month_end(date(2024, 6, 28), bad)
