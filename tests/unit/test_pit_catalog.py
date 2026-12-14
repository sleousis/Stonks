"""Every catalogued strategy is blind to the future behind a point-in-time
lake (BL-49).

Two lakes share the same past. The planted one also holds future rows of
every kind a strategy may read: bars after the decision (with prices that
would flip any signal), a statement filed later, a later macro print,
share count, split and dividend, a bond yield, a TVL print and a new ticker.
Each strategy answers on a ``PointInTimeLake`` of both at the decision day,
and again when it is asked about a later day by mistake: the answers must
match.
"""

from __future__ import annotations

import pytest

from stonks.core.interval import Interval
from stonks.lab.catalog import strategy_catalog
from stonks.store.pit import PitSession
from stonks.strategies._common import decision_interval
from tests.fixtures.planted_lake import DATES, LATER, TICKERS, D, build_lake, default_factory


@pytest.fixture(scope="module")
def lakes():
    past, planted = build_lake(False), build_lake(True)
    yield past, planted
    past.close()
    planted.close()


def _answers(factory, lake, asked):
    view = PitSession(lake).at(D, decision_interval=Interval.DAY_1)
    strategy = factory()
    out = {}
    with decision_interval(Interval.DAY_1):
        for ticker in TICKERS:
            try:
                out[ticker] = strategy.estimate_return(ticker, asked, view)
            except Exception as exc:  # a strategy may refuse a daily-only lake
                out[ticker] = f"error: {type(exc).__name__}"
    return out


def test_the_planted_rows_would_change_a_raw_read(lakes):
    past, planted = lakes
    assert len(planted.get_bars("A.US", Interval.DAY_1, DATES[0], DATES[-1])) > len(
        past.get_bars("A.US", Interval.DAY_1, DATES[0], DATES[-1])
    )
    assert len(planted.get_statement_history("income_statement", "A.US")) == 9


@pytest.mark.parametrize("name", sorted(strategy_catalog()))
def test_catalog_strategy_is_blind_to_planted_future_rows(name, lakes):
    past, planted = lakes
    factory = default_factory(strategy_catalog()[name])
    assert _answers(factory, past, D) == _answers(factory, planted, D)


@pytest.mark.parametrize("name", sorted(strategy_catalog()))
def test_asking_about_a_later_day_by_mistake_still_reads_no_future(name, lakes):
    past, planted = lakes
    factory = default_factory(strategy_catalog()[name])
    assert _answers(factory, past, LATER) == _answers(factory, planted, LATER)


def _raw_answers(factory, lake, asked):
    strategy = factory()
    out = {}
    with decision_interval(Interval.DAY_1):
        for ticker in TICKERS:
            try:
                out[ticker] = strategy.estimate_return(ticker, asked, lake)
            except Exception as exc:
                out[ticker] = f"error: {type(exc).__name__}"
    return out


@pytest.mark.parametrize("name", sorted(strategy_catalog()))
def test_the_proxy_changes_nothing_when_the_lake_holds_no_future(name, lakes):
    past, _ = lakes
    factory = default_factory(strategy_catalog()[name])
    assert _answers(factory, past, D) == _raw_answers(factory, past, D)


_LAKE_UNIVERSE = sorted(
    name
    for name, cls in strategy_catalog().items()
    if "universe" in {s.name for s in cls.parameter_spec()}
)


@pytest.mark.parametrize("name", _LAKE_UNIVERSE)
def test_a_lake_wide_universe_never_lists_a_future_name(name, lakes):
    past, planted = lakes
    cls = strategy_catalog()[name]
    base = default_factory(cls)

    def factory():
        strategy = base()
        strategy.params["universe"] = ""  # the lake's own names
        return strategy

    assert _answers(factory, past, D) == _answers(factory, planted, D)
