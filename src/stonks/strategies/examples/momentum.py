"""Momentum — a technical-indicator reference strategy.

Computes the trailing return over ``lookback_days`` bars that end
``skip_days`` bars ago, and estimates expected forward return to be that
same value (a crude but standard proxy for momentum). A name that stopped
trading has no score. Decide logic: buy the top-ranked ticker that has a
price with available cash; sell any existing holdings that no longer appear
in the current ranking.

Defaults (BL-43): a six-month lookback that skips the last month. Chan
finds momentum at 3 to 12 months, and one month is the short-term
reversal horizon, so Gray and Vogel skip it. The old default (20 bars, no
skip) sat right on that reversal horizon.

Old param sets: a param set that sets ``lookback_days`` but not
``skip_days`` (every set saved before BL-43) keeps its original meaning,
``skip_days=0``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from stonks.core.interval import Interval
from stonks.core.params import ParameterSpec
from stonks.core.types import Features, Order, Portfolio
from stonks.strategies._common import LakeBarCaches, is_fresh
from stonks.strategies._vectorized import still_trading
from stonks.strategies.base import BaseStrategy
from stonks.strategies.block import block_is_current, per_bar_block, stamp_cutoffs


class Momentum(BaseStrategy):
    id = "momentum"
    title = "Momentum"
    summary = "Holds the stocks that rose most over the last six months, skipping the latest month."
    hypothesis = (
        "Stocks that rose most over the last six months, skipping the last "
        "month, keep rising for a few months: investors under-react to news "
        "and then herd. Losers are the late sellers. Fails in sharp "
        "reversals such as bear-market rebounds."
    )
    alpha_family = "trend"
    premise = "trend"
    label_horizon_bars = 21
    required_history_bars = 148
    parallel_scoring = True

    def param_metadata(self) -> dict[str, int]:
        p = self.params
        return {
            "required_history_bars": int(p["lookback_days"]) + int(p["skip_days"]) + 1,
        }

    def __init__(self, params: Any) -> None:
        params = dict(params)
        if "lookback_days" in params and "skip_days" not in params:
            params["skip_days"] = 0  # a pre-BL-43 param set: no skip
        super().__init__(params)
        # A backtest calls estimate_return for every ticker on every bar;
        # the per-instance, per-lake bar cache reads each ticker's history
        # once and slices it to ``as_of`` in memory.
        self._bar_caches = LakeBarCaches()

    @classmethod
    def parameter_spec(cls):
        return [
            ParameterSpec(
                name="lookback_days",
                kind="int",
                default=126,
                # Tuning range: 63-252 is the momentum horizon; 5 is kept
                # as the floor so param sets saved before BL-43 still load.
                bounds=(5, 252),
                description="Lookback window for trailing return, in bars.",
            ),
            ParameterSpec(
                name="skip_days",
                kind="int",
                default=21,
                bounds=(0, 63),
                # Fixed, not tuned (P4): the skip month is the literature's
                # choice, and tuning it adds a parameter to overfit.
                tunable=False,
                description="Most recent bars left out of the window (the reversal month).",
            ),
            ParameterSpec(
                name="threshold",
                kind="float",
                default=0.0,
                bounds=(-1.0, 1.0),
                description="Minimum trailing return to become a pick.",
            ),
            ParameterSpec(
                name="allocation",
                kind="float",
                default=1.0,
                bounds=(0.0, 1.0),
                tunable=False,
                description="Fraction of cash deployed on the top pick.",
            ),
        ]

    def extract_features(self, ticker: str, as_of: date, lake: Any) -> Features:
        r = self._lookback_return(ticker, as_of, lake)
        return Features(values={"r_lookback": r} if r is not None else {})

    def estimate_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        r = self._lookback_return(ticker, as_of, lake)
        if r is None:
            return None
        return r if r > self.params["threshold"] else None

    def decide(
        self,
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
        as_of: date,
    ) -> list[Order]:
        orders: list[Order] = []

        picked_tickers = {t for _, t in my_picks}

        # 1. sell positions that fell out of the ranking
        for ticker, qty in list(portfolio.positions.items()):
            if qty > 0 and ticker not in picked_tickers:
                orders.append(
                    Order(
                        client_id=f"{self.id}:sell:{ticker}:{as_of.isoformat()}",
                        ticker=ticker,
                        side="sell",
                        quantity=qty,
                        order_type="market",
                        strategy_id=self.id,
                    )
                )

        # 2. buy the best pick we can price, unless we hold a better one
        top = self._pick_to_buy(my_picks, portfolio, prices)
        if top is not None and portfolio.cash > 0:
            qty = (portfolio.cash * float(self.params["allocation"])) / prices[top]
            if qty > 0:
                orders.append(
                    Order(
                        client_id=f"{self.id}:buy:{top}:{as_of.isoformat()}",
                        ticker=top,
                        side="buy",
                        quantity=qty,
                        order_type="market",
                        strategy_id=self.id,
                    )
                )

        return orders

    @staticmethod
    def _pick_to_buy(
        my_picks: Sequence[tuple[float, str]],
        portfolio: Portfolio,
        prices: Mapping[str, float],
    ) -> str | None:
        """The best pick with a price, or ``None`` when a pick at least as
        good is already held."""
        for _, ticker in sorted(my_picks, key=lambda p: p[0], reverse=True):
            if portfolio.positions.get(ticker, 0.0) > 0:
                return None
            if (prices.get(ticker) or 0.0) > 0:
                return ticker
        return None

    # ---- vectorised pre-screen (BL-49, lab/vectorized.py) --------------------

    @classmethod
    def target_positions(cls, closes: pd.DataFrame, params: Mapping[str, Any]) -> pd.DataFrame:
        """Weights ``decide`` would hold after each close, for a whole table
        of daily closes at once: flat until a pick, then ``allocation`` in
        the top pick, kept while it stays a pick. A switch takes two bars
        (the sell frees the cash, the buy follows at the next decision),
        exactly as in the event engine."""
        p = cls(dict(params)).params
        lookback, skip = int(p["lookback_days"]), int(p["skip_days"])
        values = closes.to_numpy(dtype=float)
        n_bars, n_tickers = values.shape
        score = np.full((n_bars, n_tickers), np.nan)
        start = lookback + skip
        if n_bars > start:
            past, now = values[: n_bars - start], values[lookback : n_bars - skip]
            with np.errstate(divide="ignore", invalid="ignore"):
                score[start:] = np.where(past > 0, now / past - 1.0, np.nan)
        picks = np.nan_to_num(score, nan=-np.inf) > float(p["threshold"])
        picks &= still_trading(closes)
        weights = np.zeros((n_bars, n_tickers))
        held = -1
        for t in range(n_bars):
            if held >= 0:
                if not picks[t, held]:
                    held = -1  # sold at the next open; no cash to buy with yet
            elif picks[t].any():
                held = int(np.argmax(np.where(picks[t], score[t], -np.inf)))
            if held >= 0:
                weights[t, held] = float(p["allocation"])
        return pd.DataFrame(weights, index=closes.index, columns=closes.columns)

    # ---- internals ---------------------------------------------------------

    def score_block(
        self, tickers: Sequence[str], stamps: Sequence[datetime], lake: Any
    ) -> dict[str, np.ndarray] | None:
        """:meth:`estimate_return` for every ticker and stamp at once
        (REQ-LEAD-SPEED-5, ``strategies/block.py``)."""
        if lake is None or not block_is_current(type(self), "score_block", "_lookback_return"):
            return None
        lookback = int(self.params["lookback_days"])
        skip = int(self.params["skip_days"])
        threshold = float(self.params["threshold"])
        need = lookback + skip + 1

        def per_bar(closes: np.ndarray) -> np.ndarray:
            out = np.full(len(closes), np.nan)
            if len(closes) < need:
                return out
            past = closes[: len(closes) - need + 1]
            now = closes[lookback : len(closes) - skip]
            with np.errstate(divide="ignore", invalid="ignore"):
                r = np.where(past > 0, now / past - 1.0, np.nan)
            out[need - 1 :] = np.where(r > threshold, r, np.nan)
            return out

        cache = self._bar_caches.for_lake(lake)
        cutoffs = stamp_cutoffs(stamps, Interval.DAY_1)
        return per_bar_block(cache, tickers, Interval.DAY_1, cutoffs, per_bar, trading_at=stamps)

    def _lookback_return(self, ticker: str, as_of: date, lake: Any) -> float | None:
        if lake is None:
            return None
        lookback = int(self.params["lookback_days"])
        skip = int(self.params["skip_days"])
        # Only daily bars complete at this decision (RS-03): the day's own
        # bar at a daily decision, the previous session's mid-session.
        cache = self._bar_caches.for_lake(lake)
        if not is_fresh(cache, ticker, as_of):
            return None  # it stopped trading: its last rise must not block the others
        closes = cache.last_n_closes(ticker, Interval.DAY_1, as_of, lookback + skip + 1)
        if len(closes) < lookback + skip + 1:
            return None
        past, now = closes[0], closes[-1 - skip]
        if past <= 0:
            return None
        return float(now / past - 1.0)
