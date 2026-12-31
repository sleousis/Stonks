"""The daily history a pipeline backtest decides on, read once per run.

A decision needs each name's volatility on that day, and only some risk rules
read its bars. So :class:`VolTable` works out every day's volatility of a run
in one pass, with the numbers ``portfolio.pipeline.vols_from_history`` gives
on that day's slice, and :class:`VisibleHistory` cuts a name's slice when a
rule asks for it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from datetime import date

import numpy as np
import pandas as pd

from stonks.features.volatility import annualize
from stonks.portfolio.pipeline import VOL_PERIODS_PER_YEAR, VOL_SPAN, vols_from_history


def visible_bars(frame: pd.DataFrame, day: date) -> int:
    """How many bars of ``frame`` (daily, oldest first) are dated up to
    ``day``."""
    return int(np.searchsorted(frame.index.to_numpy(), np.datetime64(day), side="right"))


class VisibleHistory(Mapping[str, pd.DataFrame]):
    """``ticker -> its last bars up to a day``, each cut on first read."""

    def __init__(
        self,
        history: Mapping[str, pd.DataFrame],
        day: date,
        bars: int,
        rebase: Callable[[str, pd.DataFrame], pd.DataFrame],
    ) -> None:
        self._history = history
        self._bars = bars
        self._rebase = rebase
        ends = {t: visible_bars(frame, day) for t, frame in history.items()}
        self._ends = {t: end for t, end in ends.items() if end}
        self._cut: dict[str, pd.DataFrame] = {}

    def __getitem__(self, ticker: str) -> pd.DataFrame:
        if ticker not in self._cut:
            end = self._ends[ticker]
            frame = self._history[ticker].iloc[max(0, end - self._bars) : end]
            self._cut[ticker] = self._rebase(ticker, frame)
        return self._cut[ticker]

    def __iter__(self) -> Iterator[str]:
        return iter(self._ends)

    def __len__(self) -> int:
        return len(self._ends)


class VolTable:
    """Every day's annualised volatility per ticker, from the last ``bars``
    bars up to that day. A split or dividend after the day changes no return,
    so one adjusted history serves every day."""

    def __init__(self, history: Mapping[str, pd.DataFrame], bars: int) -> None:
        self._history = history
        self._vols = {
            t: _rolling_vols(frame, bars) for t, frame in history.items() if "close" in frame
        }

    def on(self, day: date) -> dict[str, float]:
        """What ``vols_from_history`` says of the bars up to ``day``."""
        out: dict[str, float] = {}
        for ticker, vols in self._vols.items():
            end = visible_bars(self._history[ticker], day)
            if end and vols[end - 1] > 0:  # NaN: too few bars
                out[ticker] = float(vols[end - 1])
        return out


def _rolling_vols(frame: pd.DataFrame, bars: int) -> np.ndarray:
    """The volatility of the last ``bars`` bars at each bar, NaN without one.

    ``ewma_vol`` starts from the first return of its slice, so the slice of
    each day starts elsewhere. With ``u`` the average started from 0, the one
    started at return ``a`` is ``u[t] + lam ** (t - a) * (r[a] ** 2 - u[a])``."""
    closes = frame["close"].to_numpy(dtype=float)
    n = len(closes)
    if n <= VOL_SPAN or bars <= VOL_SPAN:
        return np.full(n, np.nan)
    if not (np.isfinite(closes).all() and (closes > 0).all()):
        return _slice_by_slice(frame, bars)
    lam = 1.0 - 2.0 / (VOL_SPAN + 1.0)
    squares = np.zeros(n)
    squares[1:] = np.diff(np.log(closes)) ** 2
    series = pd.Series(squares)
    level = series.ewm(alpha=1.0 - lam, adjust=False).mean().to_numpy()
    at = np.arange(n)
    first = np.maximum(1, at - bars + 2)  # the first return of the slice
    variance = level + lam ** (at - first) * (squares[first] - level[first])
    moved = series.rolling(bars - 1, min_periods=1).max().to_numpy() > 0
    variance = np.where(moved, np.maximum(variance, 0.0), 0.0)  # flat: exactly 0
    variance[:VOL_SPAN] = np.nan
    return annualize(np.sqrt(variance), VOL_PERIODS_PER_YEAR)


def _slice_by_slice(frame: pd.DataFrame, bars: int) -> np.ndarray:
    """The same for a history with a missing or impossible close."""
    out = np.full(len(frame), np.nan)
    for end in range(1, len(frame) + 1):
        found = vols_from_history({"": frame.iloc[max(0, end - bars) : end]})
        out[end - 1] = found.get("", np.nan)
    return out
