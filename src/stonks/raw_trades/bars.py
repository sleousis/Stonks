"""Bars shorter than a minute, built from stored trades (REQ-LEAD-TICK-3).

For charts and fills only. A strategy never sees one: its shortest bar is
one minute (LEAD19), and :class:`~stonks.core.interval.Interval` has no
seconds.

The rules are those of the live :class:`~stonks.streaming.bars.BarBuilder`:
a bar opens with its earliest trade and closes with its latest, trades that
share a timestamp keep their order, and a stretch without a trade has no bar.
Sizes are summed in whole steps of 1e-8, so the bars of one minute add up to
exactly the minute's volume, also for fractions of a coin.
"""

from __future__ import annotations

from typing import Any, Literal, get_args

import numpy as np
import pandas as pd

SecondStep = Literal[1, 5, 15, 30]
SECOND_STEPS: tuple[SecondStep, ...] = get_args(SecondStep)

BAR_COLUMNS = ("timestamp", "open", "high", "low", "close", "volume", "trades")

#: The smallest part of a share or a coin that counts.
_UNIT = 1e-8


def bars_from_trades(trades: pd.DataFrame, seconds: int) -> pd.DataFrame:
    """``trades`` (``timestamp`` naive UTC, ``price``, ``size``, oldest
    first) as bars of ``seconds``, aligned to the clock: a 15 second bar
    starts at :00, :15, :30 or :45."""
    if seconds not in SECOND_STEPS and seconds != 60:
        raise ValueError(f"bars of {seconds} s are not built, pick one of {SECOND_STEPS}")
    if trades.empty:
        return pd.DataFrame(columns=list(BAR_COLUMNS))
    stamps = pd.to_datetime(trades["timestamp"]).astype("datetime64[us]")
    start = stamps.dt.floor(f"{seconds}s")
    units = np.rint(trades["size"].to_numpy(dtype=float) / _UNIT).astype("int64")
    frame = pd.DataFrame(
        {"timestamp": start, "price": trades["price"].astype(float), "units": units}
    )
    grouped: Any = frame.groupby("timestamp", sort=True)
    bars: Any = grouped["price"].agg(open="first", high="max", low="min", close="last")
    bars["volume"] = grouped["units"].sum() * _UNIT
    bars["volume"] = bars["volume"].round(8)
    bars["trades"] = grouped.size()
    return bars.reset_index()[list(BAR_COLUMNS)]


def merge_bars(bars: pd.DataFrame, seconds: int) -> pd.DataFrame:
    """Shorter bars added up to bars of ``seconds``, the same as building
    those from the trades."""
    if bars.empty:
        return bars
    start = pd.to_datetime(bars["timestamp"]).dt.floor(f"{seconds}s")
    units = np.rint(bars["volume"].to_numpy(dtype=float) / _UNIT).astype("int64")
    frame = bars.assign(timestamp=start, units=units)
    grouped: Any = frame.groupby("timestamp", sort=True)
    out: Any = pd.DataFrame(
        {
            "open": grouped["open"].first(),
            "high": grouped["high"].max(),
            "low": grouped["low"].min(),
            "close": grouped["close"].last(),
            "volume": (grouped["units"].sum() * _UNIT).round(8),
            "trades": grouped["trades"].sum(),
        }
    )
    return out.reset_index()[list(BAR_COLUMNS)]
