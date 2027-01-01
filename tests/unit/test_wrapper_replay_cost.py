"""A wrapper that replays past signals ranks each past day once, however many
names it is asked about. A strategy that ranks at the end of a month ranks
each month end of those days once."""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.store.pit import PitSession
from stonks.strategies.examples._cross_section import EVERY_MONTH, CrossSectionMemo
from stonks.strategies.examples.factor_strategy import FactorStrategy
from stonks.strategies.examples.quant_momentum import QuantMomentum
from stonks.strategies.last_trade_filter import LastTradeFilter
from stonks.strategies.trailing_stop import TrailingStopWrapper
from tests.unit.nt888_helpers import make_lake, write_bars

DATES = pd.bdate_range("2022-01-03", periods=330)
NAMES = [f"T{i:02d}.US" for i in range(20)]
REPLAYED = 40
#: The month ends whose ranking the replayed days read.
RANKED = [datetime(2023, 1, 31), datetime(2023, 2, 28), datetime(2023, 3, 31)]
QM = "stonks.strategies.examples.quant_momentum:QuantMomentum"
FACTOR = "stonks.strategies.examples.factor_strategy:FactorStrategy"


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = make_lake(tmp_path_factory.mktemp("replay") / "lake.duckdb")
    for i, name in enumerate(NAMES):
        wave = 0.05 * np.sin(np.arange(len(DATES)) / (6 + i))
        write_bars(db, name, DATES, 50.0 * np.exp(0.0005 * i * np.arange(len(DATES)) + wave))
    # one name with holes, so its last bars reach further back than the others'
    write_bars(db, "GAP.US", DATES[::2], 40.0 + 0.1 * np.arange(len(DATES[::2])))
    yield db
    db.close()


def _view(lake: Any, names: list[str], i: int = -1) -> tuple[datetime, Any]:
    at = DATES[i].to_pydatetime()
    return at, PitSession(lake, listed=names).at(at, decision_interval=Interval.DAY_1)


def _wrapped(cls: type, names: list[str]) -> Any:
    inner = {"top_pct": 0.5, "universe": ",".join(names), "rebalance_months": EVERY_MONTH}
    return cls({"inner_class_path": QM, "inner_params": inner, "replay_bars": REPLAYED})


@pytest.mark.parametrize("cls", [TrailingStopWrapper, LastTradeFilter])
@pytest.mark.parametrize("n", [10, 20])
def test_the_first_decision_ranks_each_day_once(lake, monkeypatch, cls, n):
    ranked: list[Any] = []
    whole = QuantMomentum.score_universe

    def counted(self: Any, tickers: Any, as_of: Any, lake: Any) -> dict[str, float]:
        ranked.append(as_of)
        return whole(self, tickers, as_of, lake)

    monkeypatch.setattr(QuantMomentum, "score_universe", counted)
    names = NAMES[:n]
    strategy = _wrapped(cls, names)
    at, view = _view(lake, names)
    for t in names:
        strategy.estimate_return(t, at, view)
    assert sorted(ranked) == RANKED


@pytest.mark.parametrize("cls", [TrailingStopWrapper, LastTradeFilter])
def test_the_answers_are_those_of_asking_name_by_name(lake, cls):
    names = [*NAMES[:8], "GAP.US"]
    at, view = _view(lake, names)
    together = _wrapped(cls, names)
    alone = {}
    for t in names:
        _, own = _view(lake, names)
        alone[t] = _wrapped(cls, names).estimate_return(t, at, own)
    assert {t: together.estimate_return(t, at, view) for t in names} == alone


def test_a_replay_inside_a_replay_ranks_each_day_once(lake, monkeypatch):
    ranked: list[Any] = []
    whole = QuantMomentum.score_universe
    monkeypatch.setattr(
        QuantMomentum,
        "score_universe",
        lambda self, tickers, as_of, lake: (
            ranked.append(as_of) or whole(self, tickers, as_of, lake)
        ),
    )
    names = NAMES[:6]
    inner = _wrapped(LastTradeFilter, names)
    strategy = TrailingStopWrapper(
        {
            "inner_class_path": "stonks.strategies.last_trade_filter:LastTradeFilter",
            "inner_params": inner.params,
            "replay_bars": REPLAYED,
        }
    )
    at, view = _view(lake, names)
    for t in names:
        strategy.estimate_return(t, at, view)
    assert sorted(ranked) == [datetime(2022, 11, 30), datetime(2022, 12, 30), *RANKED]


def test_the_sell_band_is_the_one_of_the_day_decided(lake):
    """A name whose bars reach further back makes the replay rank older days
    last. The strategy still decides with today's band."""
    names = [*NAMES[:6], "GAP.US"]
    params = {
        "factor": "$close / Ref($close, 20) - 1",
        "top_pct": 0.2,
        "sell_pct": 0.6,
        "universe": ",".join(names),
    }
    at, view = _view(lake, names)
    plain = FactorStrategy(params)
    plain.estimate_return(names[0], at, view)
    wrapped = TrailingStopWrapper(
        {"inner_class_path": FACTOR, "inner_params": params, "replay_bars": REPLAYED}
    )
    for t in names:
        wrapped.estimate_return(t, at, view)
    held = Portfolio(0.0, dict.fromkeys(names, 1.0))
    day = at.date()
    assert wrapped.inner._kept([], held, day) == plain._kept([], held, day) != []
    assert wrapped.inner.explain(names[0], at, view) == plain.explain(names[0], at, view)


def test_a_memo_keeps_one_day_when_nothing_is_replayed():
    class Lake: ...

    memo, lake, asked = CrossSectionMemo(), Lake(), []
    for day in (1, 2, 1):
        memo.get(lake, day, lambda day=day: asked.append(day))  # type: ignore[arg-type]
    assert asked == [1, 2, 1]
