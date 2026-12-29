"""Bars, specs and a one-name book for the Pine tests."""

from __future__ import annotations

from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.entries import PositionEntry
from stonks.core.types import Portfolio
from stonks.strategies.rule_based import RuleStrategy
from stonks.strategies.rules.pine import PineCosts, PineExport, PineSource, export_pine
from stonks.strategies.rules.sample import SampleLake
from stonks.strategies.rules.spec import RuleSpec, validate_spec
from tests.unit.pine.runner import Trade

SOURCE = PineSource("My rules", "draft, version 3", date(2026, 12, 28), "v3")


def num(value: float) -> dict[str, Any]:
    return {"type": "constant", "value": value}


def of(name: str) -> dict[str, Any]:
    return {"type": "indicator", "id": name}


def cmp(left: Any, op: str, right: Any) -> dict[str, Any]:
    return {"type": "compare", "left": left, "op": op, "right": right}


def rules(*indicators: dict[str, Any], entry: Any = None, **more: Any) -> dict[str, Any]:
    first = indicators[0]["id"]
    return {
        "version": 1,
        "name": "My rules",
        "indicators": list(indicators),
        "entry": entry or cmp(of(first), ">", num(0)),
        "rank": {"by": first},
        **more,
    }


def export(spec: Any, source: PineSource = SOURCE, cost: float | None = 0.00025) -> PineExport:
    parsed: RuleSpec = validate_spec(spec)
    return export_pine(parsed, source, None if cost is None else PineCosts(cost))


def script_of(spec: Any, source: PineSource = SOURCE) -> str:
    script = export(spec, source).script
    assert script is not None
    return script


def walk(n: int, seed: int, *, still: bool = False) -> pd.DataFrame:
    """A random walk with wide days. ``still`` adds a run without any move
    and a run that only rises, where RSI and the like have edge cases."""
    rng = np.random.default_rng(seed)
    moves = rng.normal(0.0004, 0.02, n)
    if still:
        moves[n // 3 : n // 3 + 45] = 0.0
        moves[2 * n // 3 : 2 * n // 3 + 60] = np.abs(moves[2 * n // 3 : 2 * n // 3 + 60])
    closes = 50.0 * np.exp(np.cumsum(moves))
    spread = closes * rng.uniform(0.002, 0.03, n)
    return pd.DataFrame(
        {
            "timestamp": pd.bdate_range("2021-01-04", periods=n),
            "open": closes * (1 + rng.normal(0, 0.006, n)),
            "high": closes + spread,
            "low": closes - spread,
            "close": closes,
            "volume": rng.integers(1_000, 90_000, n).astype(float),
        }
    )


def our_trades(spec: Any, bars: pd.DataFrame, asset_class: str = "equity") -> list[Trade]:
    """What :class:`RuleStrategy` buys and sells with this one name: it
    decides on every close and fills at the next open, as a backtest does."""
    strategy = RuleStrategy({"spec": spec})
    lake = SampleLake({"X": bars}, {"X": asset_class})
    stamps = [t.to_pydatetime() for t in bars["timestamp"]]
    opens, closes = bars["open"].tolist(), bars["close"].tolist()
    trades: list[Trade] = []
    side: str | None = None
    for i, now in enumerate(stamps):
        held = trades[-1] if trades and trades[-1].sold is None else None
        if side == "buy":
            held = Trade(i, opens[i])
            trades.append(held)
        elif side == "sell":
            assert held is not None
            held.sold, held.got, held = i, opens[i], None
        score = strategy.estimate_return("X", now, lake)
        book = Portfolio(
            cash=1_000.0,
            positions={"X": 1.0} if held else {},
            entries={"X": PositionEntry(held.price, stamps[held.bought])} if held else {},
        )
        picks = [(score, "X")] if score is not None else []
        orders = strategy.decide(picks, book, {"X": closes[i]}, now)
        side = orders[0].side if orders else None
    return trades
