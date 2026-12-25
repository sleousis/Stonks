"""The market filter over many days says what the strategy says on each one
(REQ-STRAT-STUDIO-21, P12): the Studio shows two years of decisions, and one
of them must never differ from the backtest or the daily run."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PitSession
from stonks.strategies._common import decision_interval
from stonks.strategies.flow.blocks.decide_hold import trend_sign, vix_sign
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.gate import signs_showing
from stonks.strategies.rules.sample import synthetic_bars
from stonks.strategies.rules.spec import RegimeGate

DAY = Interval.parse("1d")
TREND = trend_sign("MKT.US", 50)
VIX = vix_sign(25.0)


@pytest.fixture
def market(lake: DuckDBLake) -> tuple[DuckDBLake, np.ndarray]:
    """Two years of a stock and its market, and thirty years of the VIX with
    one print seen again later with another value."""
    bars = synthetic_bars(500, seed=3, start="2022-01-03")
    lake.upsert_bars(bars.assign(ticker="MKT.US"), DAY)
    lake.upsert_bars(synthetic_bars(500, seed=1, start="2022-01-03").assign(ticker="A.US"), DAY)
    days = pd.bdate_range("1994-01-03", pd.Timestamp(bars["timestamp"].iloc[-1]))
    vix = pd.DataFrame(
        {
            "country_iso": "USA",
            "country_name": "United States",
            "indicator": "vix_spot",
            "observation_date": days.date,
            "period": "daily",
            "value": 22.0 + 8.0 * np.sin(np.arange(len(days)) / 9.0),
        }
    )
    lake.upsert_macro_indicators(vix, known_at=datetime(1994, 1, 1))
    changed = vix.tail(40).head(20).assign(value=60.0)
    seen = datetime.combine(changed["observation_date"].iloc[-1], datetime.min.time())
    lake.upsert_macro_indicators(changed, known_at=seen + timedelta(days=5))
    return lake, bars["timestamp"].to_numpy().astype("datetime64[us]")


@pytest.mark.parametrize(
    "gate",
    [
        {"conditions": [TREND]},
        {"conditions": [VIX]},
        {"conditions": [TREND, VIX]},
        {"conditions": [TREND, VIX], "k": 2},
        {"conditions": [trend_sign("NONE.US", 50)]},
        {"conditions": [VIX | {"transform": "change", "threshold": 0.5}]},
    ],
)
def test_every_day_says_what_the_strategy_says(
    market: tuple[DuckDBLake, np.ndarray], gate: dict[str, Any]
) -> None:
    lake, stamps = market
    asked = stamps[-90:]
    parsed = RegimeGate.model_validate(gate)
    showed = signs_showing(parsed, lake, asked, DAY)
    assert list(showed) == list(asked)

    spec = {
        "version": 1,
        "indicators": [{"id": "close", "kind": "close"}],
        "entry": {
            "type": "compare",
            "left": {"type": "indicator", "id": "close"},
            "op": ">",
            "right": {"type": "constant", "value": 0},
        },
        "rank": {"by": "close"},
        "regime": gate,
    }
    strategy = RuleStrategy({"spec": spec})
    session = PitSession(lake)
    said = {}
    with decision_interval(DAY):
        for stamp in asked:
            as_of = stamp.item()
            view = session.at(as_of, decision_interval=DAY)
            strategy.estimate_return("A.US", as_of, view)
            said[stamp] = strategy.regime_shut(as_of)
    assert {s: len(v) >= parsed.k for s, v in showed.items()} == said
    if gate["conditions"][0].get("ticker") != "NONE.US":
        assert len(set(said.values())) == 2, "the days shown hold both answers"
    else:
        assert not any(said.values()), "a sign that cannot be judged holds nothing back"


def test_no_day_asked_for_reads_nothing() -> None:
    gate = RegimeGate.model_validate({"conditions": [TREND]})
    assert signs_showing(gate, None, [], DAY) == {}
