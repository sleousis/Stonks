"""Point-in-time back-adjustment of bar history for splits and dividends.

Signals read price *history*; a 10:1 split or a large dividend would look
like a crash in raw prices. This module computes, for one ticker's bar
series, the factor that turns raw OHLC into adjusted OHLC.

Policy (causal, "as of" adjustment)
-----------------------------------
History read **as of** bar ``d`` is adjusted only by events effective on or
before ``d``: bar ``t <= d`` is multiplied by the product of the factors
of every event effective in ``(t, d]``. Events after ``d`` never touch the
result, so a backtest sees exactly what a trader could have computed that
day, and the latest bar as of ``d`` is always its raw price (so adjusted
levels line up with the raw prices orders fill at).

Implementation: one reverse cumulative product ``F[i]`` = product of the
factors of events effective after bar ``i`` over the whole series; the
series as of the bar at index ``hi - 1`` is ``raw[lo:hi] * F[lo:hi] /
F[hi - 1]``. Each event's factor depends only on the close of the bar
before its ex-date, so this is causal; building ``F`` is O(n) once per
series and each as-of slice is O(window).

Share volume
------------
The lake stores volume in the shares of the bar's own day (``as_traded``,
:data:`~stonks.core.corporate_actions.VolumeBasis`), next to the as-traded
close. This module is the only one that restates it: the volume factor of a
:class:`SeriesAdjustment` from the splits, :func:`later_split_ratio` for a
fixed later day, and :func:`volume_against_price` (or its SQL form) next to
prices scaled by a known factor.

Factor sources, never mixed (mixing would double-adjust, since a vendor's
``adj_close`` already includes splits *and* dividends):

1. **Corporate-action events** when the ticker has any: a split of ratio
   ``r`` scales earlier prices by ``1 / r`` (and volume by ``r``); a cash
   dividend ``D`` scales earlier prices by ``1 - D / close_prev``, with
   ``close_prev`` the raw close of the last bar before the ex-date (in
   post-split shares when a split takes effect on the same bar).
2. Otherwise the vendor's ``adj_close / close`` ratio. The ratio can't
   separate splits from dividends, so volume moves against the whole of it
   (as in :func:`volume_against_price`): a split that only the vendor's
   adjusted close shows leaves no jump in volume, and adjusted price times
   volume is the money that traded. Missing ratios take the next known one.
   A ratio that never changes is the identity.

An event takes effect on the first bar dated on or after its ex-date
(intraday bars included), matching the backtest engine's accounting.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import date

import numpy as np
import pandas as pd

from stonks.core.corporate_actions import CorporateAction, Split

#: How prices are adjusted wherever a strategy reads bars: the lab's
#: backtests and the production tick share the same readers
#: (``stonks.strategies._common``), so both use this policy. Every lab
#: manifest records it (REQ-LAB-DATA-14). Bump ``version`` when the method
#: changes, so ``stonks lab verify`` can tell runs apart.
ADJUSTMENT_POLICY: dict[str, str | int] = {
    "signals": "adjusted",
    "fills": "raw",
    "method": "as_of_back_adjustment",
    "factors": "corporate_actions_else_vendor_adj_close",
    "version": 2,
}

#: The columns a price factor scales (volume has its own factor).
PRICE_COLUMNS = ("open", "high", "low", "close")
_PRICE_COLS = PRICE_COLUMNS


def later_split_ratio(
    days: Iterable[date], actions: Iterable[CorporateAction], *, until: date | None = None
) -> np.ndarray:
    """New shares per share of each of ``days`` over every split among
    ``actions`` after it (and up to ``until``): 10 for a day before a ten for
    one split, 1 from the split day on. An as-traded volume times this is in
    today's shares, and a volume in today's shares divided by it is as traded."""
    stamps = np.array([np.datetime64(d, "D") for d in days], dtype="datetime64[D]")
    events = sorted(
        (a for a in actions if isinstance(a, Split) and (until is None or a.ex_date <= until)),
        key=lambda s: s.ex_date,
    )
    if not events:
        return np.ones(len(stamps))
    ex_dates = np.array([np.datetime64(s.ex_date, "D") for s in events], dtype="datetime64[D]")
    # after[i]: the product of the splits from the i-th on, 1 past the last
    after = np.append(np.cumprod([s.ratio for s in reversed(events)])[::-1], 1.0)
    return after[np.searchsorted(ex_dates, stamps, side="right")]


def volume_against_price(volume: pd.Series, price_factor: pd.Series | float) -> pd.Series:
    """As-traded ``volume`` next to prices multiplied by ``price_factor``: it
    moves the other way, so price times volume stays the money that traded."""
    return volume / price_factor


def volume_against_price_sql(volume: str, close: str, adj_close: str) -> str:
    """:func:`volume_against_price` as a SQL expression over a bar's columns,
    next to its adjusted close. For queries that compare the volume of one day
    with another's. Volume stays as it is where either close is missing."""
    return (
        f"CASE WHEN {close} > 0 AND {adj_close} > 0"
        f" THEN {volume} * {close} / {adj_close} ELSE {volume} END"
    )


@dataclass(frozen=True)
class SeriesAdjustment:
    """Back-adjustment factors for one bar series (``None`` = identity)."""

    price: np.ndarray | None = None
    volume: np.ndarray | None = None

    @property
    def is_identity(self) -> bool:
        return self.price is None and self.volume is None

    @classmethod
    def build(cls, frame: pd.DataFrame, events: Sequence[CorporateAction]) -> SeriesAdjustment:
        """Factors for ``frame`` (one ticker, oldest first, with ``timestamp``
        and ``close``; ``adj_close`` optional) from ``events``, falling back
        to ``adj_close`` when there are none."""
        if frame is None or frame.empty:
            return cls()
        closes = frame["close"].to_numpy(dtype=float)
        if events:
            timestamps = pd.to_datetime(frame["timestamp"]).to_numpy(dtype="datetime64[us]")
            return _from_events(timestamps, closes, events)
        if "adj_close" in frame.columns:
            price = _from_adj_close(closes, frame["adj_close"].to_numpy(dtype=float))
            return cls(price=price, volume=None if price is None else 1.0 / price)
        return cls()

    def closes(self, raw: np.ndarray, lo: int, hi: int) -> np.ndarray:
        """Adjusted ``raw[lo:hi]`` as of bar ``hi - 1`` (a copy)."""
        out = np.array(raw[lo:hi], dtype=float)
        if self.price is not None and hi > lo:
            out *= self.price[lo:hi] / self.price[hi - 1]
        return out

    def apply(self, frame: pd.DataFrame, lo: int, hi: int) -> pd.DataFrame:
        """Rows ``lo:hi`` of ``frame`` with OHLC (and volume) adjusted as of
        row ``hi - 1``; re-indexed ``0..len-1``. ``frame`` is not modified."""
        out = frame.iloc[lo:hi].reset_index(drop=True)
        if hi <= lo or self.is_identity:
            return out
        if self.price is not None:
            scale = self.price[lo:hi] / self.price[hi - 1]
            for col in _PRICE_COLS:
                if col in out.columns:
                    out[col] = out[col].to_numpy(dtype=float) * scale
        if self.volume is not None and "volume" in out.columns:
            out["volume"] = out["volume"].to_numpy(dtype=float) * (
                self.volume[lo:hi] / self.volume[hi - 1]
            )
        return out


def many_series_factors(
    codes: np.ndarray,
    timestamps: np.ndarray,
    closes: np.ndarray,
    adj_closes: np.ndarray,
    events_of: Callable[[int], Sequence[CorporateAction]],
) -> tuple[np.ndarray, np.ndarray]:
    """The price and volume factors of :meth:`SeriesAdjustment.build` for
    many series at once, 1 where nothing adjusts. The rows of one series
    share a code, stand together and are oldest first. ``events_of`` gives a
    code's corporate actions. The vendor ratios are worked out as whole
    columns, so only the series with actions cost a step each."""
    price, volume = np.ones(len(codes)), np.ones(len(codes))
    if not len(codes):
        return price, volume
    starts = np.flatnonzero(np.r_[True, codes[1:] != codes[:-1]])
    ends = np.r_[starts[1:], len(codes)]
    vendor = np.zeros(len(codes), dtype=bool)
    for lo, hi in zip(starts, ends, strict=True):
        events = events_of(int(codes[lo]))
        if not events:
            vendor[lo:hi] = True
            continue
        built = _from_events(timestamps[lo:hi], closes[lo:hi], events)
        if built.price is not None:
            price[lo:hi] = built.price
        if built.volume is not None:
            volume[lo:hi] = built.volume
    if vendor.any():
        ratio = pd.Series(_vendor_ratio(closes, adj_closes))
        by_series = ratio.groupby(codes, sort=False)
        ratio = by_series.bfill().groupby(codes, sort=False).ffill()
        spread = ratio.groupby(codes, sort=False)
        # a ratio that never changes, or is never known, is the identity
        varies = (spread.transform("max") > spread.transform("min")).to_numpy() & vendor
        price[varies] = ratio.to_numpy(dtype=float)[varies]
        volume[varies] = 1.0 / price[varies]
    return price, volume


def _from_events(
    timestamps: np.ndarray, closes: np.ndarray, events: Sequence[CorporateAction]
) -> SeriesAdjustment:
    n = len(closes)
    price_steps = np.ones(n + 1)
    volume_steps = np.ones(n + 1)
    touched_price = touched_volume = False
    # splits already applied at each bar, so a dividend sharing that bar is
    # measured against the prior close in the same (post-split) shares the
    # engine credits it on
    split_at: dict[int, float] = {}
    for event in events:
        # first bar dated on or after the ex-date
        idx = int(np.searchsorted(timestamps, np.datetime64(event.ex_date, "us"), side="left"))
        if idx == 0:
            continue  # no bar before the ex-date to adjust
        if isinstance(event, Split):
            price_steps[idx] /= event.ratio
            volume_steps[idx] *= event.ratio
            split_at[idx] = split_at.get(idx, 1.0) * event.ratio
            touched_price = touched_volume = True
        else:
            prev_close = closes[idx - 1] / split_at.get(idx, 1.0)
            if not prev_close > event.amount:
                continue  # nonsensical (dividend >= price); ignore
            price_steps[idx] *= 1.0 - event.amount / prev_close
            touched_price = True
    return SeriesAdjustment(
        price=_suffix_product(price_steps) if touched_price else None,
        volume=_suffix_product(volume_steps) if touched_volume else None,
    )


def _suffix_product(steps: np.ndarray) -> np.ndarray:
    """``F[i] = prod(steps[i + 1:])`` for ``i`` in ``0..len(steps) - 2``."""
    return np.cumprod(steps[::-1])[::-1][1:]


def _vendor_ratio(closes: np.ndarray, adj: np.ndarray) -> np.ndarray:
    with np.errstate(divide="ignore", invalid="ignore"):
        return np.where((closes > 0) & (adj > 0), adj / closes, np.nan)


def _from_adj_close(closes: np.ndarray, adj: np.ndarray) -> np.ndarray | None:
    series = pd.Series(_vendor_ratio(closes, adj)).bfill().ffill()
    if series.isna().all():
        return None
    values = series.to_numpy(dtype=float)
    if np.all(values == values[0]):
        return None
    return values
