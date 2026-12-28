"""The case rule as a Stonks strategy (``cases.py``), with a block path
(REQ-LEAD-SPEED-5) so the benchmark measures the engine as people run it."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, ClassVar

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec
from stonks.core.timeutil import iso
from stonks.core.types import AssetClass, Order, Portfolio
from stonks.strategies._common import LakeBarCaches
from stonks.strategies.base import BaseStrategy
from stonks.strategies.block import per_bar_block, stamp_cutoffs


class MovingAverageBook(BaseStrategy):
    id: ClassVar[str] = "bench_moving_average_book"
    title: ClassVar[str] = "Benchmark moving average book"
    hypothesis: ClassVar[str] = "None: the benchmark's fixed rule."
    applicable_asset_classes: ClassVar[tuple[AssetClass, ...]] = ("equity",)

    def __init__(self, params: Any) -> None:
        super().__init__(params)
        self._bar_caches = LakeBarCaches()

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(name="fast", kind="int", default=10, bounds=(1, 10_000)),
            ParameterSpec(name="slow", kind="int", default=30, bounds=(2, 10_000)),
            ParameterSpec(name="slot", kind="float", default=1_000.0, bounds=(0.0, 1e12)),
            ParameterSpec(name="interval", kind="categorical", default="1d", bounds=["1d", "1m"]),
        ]

    @property
    def interval(self) -> Interval:
        return Interval.parse(self.params["interval"])

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        fast, slow = int(self.params["fast"]), int(self.params["slow"])
        closes = self._bar_caches.for_lake(lake).last_n_closes(ticker, self.interval, as_of, slow)
        if len(closes) < slow:
            return None
        return 1.0 if float(closes[-fast:].mean()) > float(closes.mean()) else None

    def score_block(
        self, tickers: Sequence[str], stamps: Sequence[datetime], lake: Any
    ) -> dict[str, np.ndarray] | None:
        fast, slow = int(self.params["fast"]), int(self.params["slow"])

        def per_bar(closes: np.ndarray) -> np.ndarray:
            out = np.full(len(closes), np.nan)
            if len(closes) < slow:
                return out
            slow_ma = sliding_window_view(closes, slow).mean(axis=1)
            fast_ma = sliding_window_view(closes, fast)[slow - fast :].mean(axis=1)
            out[slow - 1 :] = np.where(fast_ma > slow_ma, 1.0, np.nan)
            return out

        cache = self._bar_caches.for_lake(lake)
        cutoffs = stamp_cutoffs(stamps, self.interval)
        return per_bar_block(cache, tickers, self.interval, cutoffs, per_bar)

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: Any,
    ) -> list[Order]:
        picked = {t for _, t in my_picks}
        stamp = iso(as_of)
        orders: list[Order] = []
        for ticker, qty in sorted(portfolio.positions.items()):
            if qty > 0 and ticker not in picked:
                orders.append(self._order(ticker, "sell", qty, stamp))
        for ticker in sorted(picked):
            price = prices.get(ticker)
            if portfolio.positions.get(ticker, 0.0) > 0 or not price or price <= 0:
                continue
            qty = float(math.floor(float(self.params["slot"]) / price))
            if qty > 0:
                orders.append(self._order(ticker, "buy", qty, stamp))
        return orders

    def _order(self, ticker: str, side: Any, qty: float, stamp: str) -> Order:
        return Order(
            client_id=f"{self.id}:{side}:{ticker}:{stamp}",
            ticker=ticker,
            side=side,
            quantity=qty,
            order_type="market",
            strategy_id=self.id,
        )
