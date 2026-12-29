"""A wrapper that blocks one name at a time never makes the others bigger
(REQ-STRAT-WRAP-4). A trend strategy splits its risk budget over every name
it was asked about, so a blocked name must still be asked and hold its share
flat."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.types import Portfolio
from stonks.store.pit import PitSession
from stonks.strategies.examples.ewmac_trend import EWMACTrend
from stonks.strategies.feature_regime import FeatureRegimeFilter
from stonks.strategies.last_trade_filter import LastTradeFilter
from stonks.strategies.trailing_stop import TrailingStopWrapper
from tests.unit.nt888_helpers import make_lake, write_bars

EWMAC = "stonks.strategies.examples.ewmac_trend:EWMACTrend"
NAMES = [f"T{i}.US" for i in range(8)]
BLOCKED = NAMES[2:]
DATES = pd.bdate_range("2022-01-03", periods=420)
LAST = DATES[-1].to_pydatetime()
CASH = 1_000_000.0


def _closes(seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    steps = rng.normal(0.0, 0.012 + 0.004 * seed, len(DATES))
    return 50.0 * np.exp(np.cumsum(0.002 + steps - steps.mean()))


@pytest.fixture(scope="module")
def lake(tmp_path_factory):
    db = make_lake(tmp_path_factory.mktemp("gates") / "lake.duckdb")
    for i, name in enumerate(NAMES):
        write_bars(db, name, DATES, _closes(i))
    yield db
    db.close()


def _weights(strategy, lake, as_of=LAST) -> dict[str, float]:
    """The share of equity each name is bought to from cash."""
    prices = {t: float(_closes(i)[-1]) for i, t in enumerate(NAMES)}
    scores = {t: strategy.estimate_return(t, as_of, lake) for t in NAMES}
    picks = [(s, t) for t, s in scores.items() if s is not None]
    orders = strategy.decide(picks, Portfolio(cash=CASH), prices, as_of)
    assert all(o.side == "buy" for o in orders)
    return {o.ticker: o.quantity * prices[o.ticker] / CASH for o in orders}


_GATES = [
    (FeatureRegimeFilter, {}, "is_risk_off", True),
    (TrailingStopWrapper, {"k_atr": 12.0, "replay_bars": 60}, "is_stopped", True),
    (LastTradeFilter, {"replay_bars": 60}, "is_admitted", False),
]


@pytest.mark.parametrize("tau", [0.05, 0.20], ids=["with cash left", "fully invested"])
@pytest.mark.parametrize(
    ("wrapper", "params", "gate", "says"), _GATES, ids=lambda v: getattr(v, "__name__", None)
)
def test_blocking_names_never_raises_the_weight_of_the_others(
    lake, monkeypatch, wrapper, params, gate, says, tau
):
    """At the lower risk target the book holds cash, so only the split of the
    risk budget could move a weight. At the higher one the book is at its
    gross cap, which must not hand the blocked share on either."""

    def run(blocked: list[str]) -> dict[str, float]:
        strategy = wrapper({"inner_class_path": EWMAC, "inner_params": {"tau": tau}, **params})
        verdict = {t: says if t in blocked else not says for t in NAMES}
        monkeypatch.setattr(strategy, gate, lambda ticker, as_of, lake: verdict[ticker])
        return _weights(strategy, lake)

    free, gated = run([]), run(BLOCKED)
    assert free == pytest.approx(_weights(EWMACTrend({"tau": tau}), lake))
    # from cash a buy stops at the near edge of the 10 percent no-trade band
    assert (sum(free.values()) > 0.89) == (tau == 0.20)
    assert len(set(free) & set(BLOCKED)) >= 4  # the block takes real positions away
    assert set(gated) == set(free) - set(BLOCKED) != set()
    for name, weight in gated.items():
        assert weight == pytest.approx(free[name], rel=1e-9), name


def test_a_stopped_name_without_a_bar_today_still_holds_its_share(tmp_path):
    """Its exchange is shut today, so its last bar was scored yesterday."""
    crash = _closes(7)
    crash[-3:] *= 0.6
    db = make_lake(tmp_path / "lake.duckdb")
    try:
        for i, name in enumerate(NAMES[:-1]):
            write_bars(db, name, DATES, _closes(i))
        write_bars(db, NAMES[-1], DATES[:-1], crash[:-1])
        wrapper = TrailingStopWrapper(
            {"inner_class_path": EWMAC, "inner_params": {}, "k_atr": 6.0, "replay_bars": 60}
        )
        session = PitSession(db)
        yesterday, today = (
            session.at(d.to_pydatetime(), decision_interval=Interval.DAY_1) for d in DATES[-2:]
        )
        for name in NAMES:
            wrapper.estimate_return(name, DATES[-2].to_pydatetime(), yesterday)
        assert wrapper.is_stopped(NAMES[-1], LAST, today)
        plain = _weights(EWMACTrend({}), session.at(LAST, decision_interval=Interval.DAY_1))
        got = _weights(wrapper, today)
        assert NAMES[-1] not in got
        for name, weight in got.items():
            assert weight <= plain[name] * (1 + 1e-9), name
    finally:
        db.close()
