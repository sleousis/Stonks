"""The case rule in plain numpy: the written rule of ``cases.py`` as code.

Every engine adapter must make the trades this makes. It is the yardstick
a new adapter is tested against before its numbers are published, and it
is never itself a published engine.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass

import numpy as np
import pandas as pd

from tools.engine_bench.cases import Case, CostRule


@dataclass(frozen=True, order=True)
class Trade:
    """One filled order, in the form every engine reports."""

    timestamp: str
    ticker: str
    side: str
    quantity: float


@dataclass(frozen=True)
class RuleRun:
    trades: tuple[Trade, ...]
    final_value: float


def moving_average_signal(closes: np.ndarray, fast: int, slow: int) -> np.ndarray:
    """1 where the fast mean is above the slow mean, 0 where not, ``NaN``
    before ``slow`` closes exist."""
    out = np.full(len(closes), np.nan)
    if len(closes) < slow:
        return out
    csum = np.concatenate([[0.0], np.cumsum(closes)])
    idx = np.arange(slow - 1, len(closes))
    slow_ma = (csum[idx + 1] - csum[idx + 1 - slow]) / slow
    fast_ma = (csum[idx + 1] - csum[idx + 1 - fast]) / fast
    out[slow - 1 :] = (fast_ma > slow_ma).astype(float)
    return out


def run_rule(
    case: Case,
    bars: Mapping[str, pd.DataFrame],
    cost: CostRule,
    fast: int | None = None,
    slow: int | None = None,
) -> RuleRun:
    fast = case.fast if fast is None else fast
    slow = case.slow if slow is None else slow
    cash = case.capital
    trades: list[Trade] = []
    final = 0.0
    for ticker, frame in sorted(bars.items()):
        closes = frame["close"].to_numpy(dtype=float)
        opens = frame["open"].to_numpy(dtype=float)
        when = [pd.Timestamp(t).isoformat() for t in frame["timestamp"]]
        signal = moving_average_signal(closes, fast, slow)
        held = 0.0
        for t in range(len(closes) - 1):
            if signal[t] == 1.0 and held == 0.0:
                qty = float(math.floor(case.slot / closes[t]))
                if qty > 0:
                    cash -= qty * opens[t + 1] + cost.fee_per_order
                    held = qty
                    trades.append(Trade(when[t + 1], ticker, "buy", qty))
            elif signal[t] == 0.0 and held > 0.0:
                cash += held * opens[t + 1] - cost.fee_per_order
                trades.append(Trade(when[t + 1], ticker, "sell", held))
                held = 0.0
        final += held * closes[-1]
    return RuleRun(tuple(sorted(trades)), cash + final)
