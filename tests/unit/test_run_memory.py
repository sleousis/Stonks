"""A strategy that is used for run after run keeps none of the runs' bars. The
survival tests backtest one fitted instance many times over."""

from __future__ import annotations

import gc
import inspect
import weakref
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.lab.catalog import is_wrapper, strategy_catalog
from stonks.store.pit import PitSession
from stonks.strategies.examples.learning_ranker import _EqualWeightBlend
from tests.unit.nt888_helpers import make_lake, write_bars

DATES = pd.bdate_range("2022-01-03", "2023-06-30")
NAMES = ["A.US", "B.US", "SPY.US"]
FACTORS = "Ref($close, 20)/$close, Std($close/Ref($close, 1)-1, 20)"


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = make_lake(tmp_path_factory.mktemp("memory") / "lake.duckdb")
    for i, name in enumerate(NAMES):
        steps = np.arange(len(DATES))
        write_bars(db, name, DATES, 50.0 * np.exp(0.0004 * i * steps + 0.03 * np.sin(steps / 9)))
    yield db
    db.close()


def _run(strategy: Any, lake: Any) -> weakref.ref[PitSession]:
    """One decision of a run of its own, and its session."""
    at = DATES[-1].to_pydatetime()
    session = PitSession(lake, listed=NAMES)
    view = session.at(at, decision_interval=Interval.DAY_1)
    prices = dict.fromkeys(NAMES, 50.0)
    picks = []
    for name in NAMES:
        score = strategy.estimate_return(name, at, view)
        if score is not None:
            picks.append((score, name))
    strategy.decide(picks, Portfolio(1000.0, {"A.US": 1.0}), prices, at)
    return weakref.ref(session)


def _strategies() -> list[Any]:
    found = [c for c in strategy_catalog().values() if not is_wrapper(c)]
    return [pytest.param(c, id=c.id) for c in found if not inspect.isabstract(c)]


@pytest.mark.parametrize("cls", _strategies())
def test_no_session_outlives_its_run(cls, lake):
    strategy = cls({})
    sessions = [_run(strategy, lake) for _ in range(3)]
    gc.collect()
    # the last one may be remembered (weakly, by its view) until the next run
    assert [s() for s in sessions] == [None] * 3


def test_a_fitted_ranker_keeps_no_session(lake):
    """The ranker scores nothing until it has a model."""
    strategy = _EqualWeightBlend({"factors": FACTORS})
    sessions = [_run(strategy, lake) for _ in range(3)]
    assert strategy.score_universe(DATES[-1], PitSession(lake, listed=NAMES).at(DATES[-1]))
    gc.collect()
    assert [s() for s in sessions] == [None] * 3
