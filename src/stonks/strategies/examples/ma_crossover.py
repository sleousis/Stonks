"""Moving-average crossover: long while the fast SMA is above the slow SMA.

Source: neurotrader888/mcpt, ``moving_average.py`` (MIT License, (c) 2023
neurotrader888), the baseline strategy of the Monte Carlo permutation test
videos. Stonks' own implementation; no code is copied.

Rule at bar ``t``: ``SMA(close, fast)`` and ``SMA(close, slow)`` over the
bars up to and including ``t``; long when fast > slow, flat otherwise.

Deliberate deviations from the original:

- ``fast < slow`` is enforced at construction (the original hard-codes
  10/30 and never checks).
- ``estimate_return`` is ``fast / slow - 1``, the size of the gap, as the
  magnitude proxy the Ranker orders picks by.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, cast

import numpy as np
import pandas as pd
from numpy.lib.stride_tricks import sliding_window_view

from stonks.core.params import ParameterSpec
from stonks.strategies._common import BarCache
from stonks.strategies._vectorized import single_ticker_weights
from stonks.strategies.examples._nt888_base import SingleTickerLongFlat, common_specs

#: Two averages closer than this share of the slow one are equal. On a flat
#: price the mean of 5 equal closes and of 30 can differ in the last bit, and
#: which one is larger changes with the price basis (a later dividend scales
#: every close). A real crossing is never this small.
_TIE = 1e-12


def _above(fast_ma: Any, slow_ma: Any) -> Any:
    """Whether the fast average is above the slow one, more than rounding.
    Floats, arrays or series."""
    return fast_ma > slow_ma * (1.0 + _TIE)


class MACrossoverStrategy(SingleTickerLongFlat):
    id = "ma_crossover"
    title = "Moving average crossover"
    summary = (
        "Buys when a fast moving average crosses above a slow one and sells when it crosses back."
    )
    hypothesis = (
        "A fast average above a slow one marks a trend that tends to "
        "persist, since investors adjust slowly to news. Fails in "
        "sideways markets, where crossovers whipsaw."
    )
    alpha_family = "trend"
    premise = "trend"
    label_horizon_bars = 20
    required_history_bars = 30

    def param_metadata(self) -> dict[str, int]:
        p = self.params
        return {
            "required_history_bars": int(p["slow"]),
        }

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        fast, slow = int(self.params["fast"]), int(self.params["slow"])
        if fast >= slow:
            raise ValueError(f"fast ({fast}) must be smaller than slow ({slow})")

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="fast",
                kind="int",
                default=10,
                # below slow's range, so every tuner corner is valid (RS-29)
                bounds=(2, 25),
                description="Fast SMA length in bars; must be smaller than slow.",
            ),
            ParameterSpec(
                name="slow",
                kind="int",
                default=30,
                bounds=(26, 200),
                description="Slow SMA length in bars.",
            ),
            *common_specs("BTC-USD.CC"),
        ]

    def _evaluate(self, cache: BarCache, ticker: str, as_of: Any) -> dict[str, float] | None:
        fast, slow = int(self.params["fast"]), int(self.params["slow"])
        closes = cache.last_n_closes(ticker, self.interval, as_of, slow)
        if len(closes) < slow or not np.isfinite(closes).all():
            return None
        fast_ma = float(closes[-fast:].mean())
        slow_ma = float(closes.mean())
        long = slow_ma > 0 and _above(fast_ma, slow_ma)
        return {
            "fast_ma": fast_ma,
            "slow_ma": slow_ma,
            "close": float(closes[-1]),
            "signal": 1.0 if long else 0.0,
            "score": fast_ma / slow_ma - 1.0 if slow_ma > 0 else 0.0,
        }

    def _block_state(self, closes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """:meth:`_evaluate` on every bar at once (REQ-LEAD-SPEED-5). Each
        mean is taken over the same window as the one-by-one path, so the
        two agree bit for bit on the same closes."""
        fast, slow = int(self.params["fast"]), int(self.params["slow"])
        signal = np.full(len(closes), np.nan)
        score = np.full(len(closes), np.nan)
        if len(closes) < slow:
            return signal, score
        window = sliding_window_view(closes, slow)
        slow_ma = window.mean(axis=1)
        fast_ma = sliding_window_view(closes, fast)[slow - fast :].mean(axis=1)
        finite = np.isfinite(window).all(axis=1)
        positive = slow_ma > 0
        with np.errstate(divide="ignore", invalid="ignore"):
            ratio = np.where(positive, fast_ma / slow_ma - 1.0, 0.0)
        long = positive & _above(fast_ma, slow_ma)
        signal[slow - 1 :] = np.where(finite, long.astype(float), np.nan)
        score[slow - 1 :] = np.where(finite, ratio, np.nan)
        return signal, score

    # ---- vectorised fast path (lab/vectorized.py) ---------------------------

    @classmethod
    def target_positions(cls, closes: pd.DataFrame, params: Mapping[str, Any]) -> pd.DataFrame:
        """Long ``allocation`` in the ticker while the fast SMA is above the
        slow one, for a whole table of daily closes. Exact against the event
        engine at ``allocation = 1``."""
        p = cls(dict(params)).params
        fast, slow = int(p["fast"]), int(p["slow"])

        def signal(column: pd.Series) -> np.ndarray:
            # pandas leaves window aggregations unannotated
            fast_ma = cast(pd.Series, column.rolling(fast).mean())
            slow_ma = cast(pd.Series, column.rolling(slow).mean())
            return np.asarray((slow_ma > 0) & _above(fast_ma, slow_ma), dtype=float)

        return single_ticker_weights(closes, p, signal)
