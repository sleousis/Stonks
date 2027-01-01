"""Forward returns from the next open, on one clock for every name.

The one rule of tear sheets, the factor bench and signal checks:

- a score on date ``t`` sees ``t``'s close and trades at the name's next
  open. Over ``h`` bars it is sold at the name's next open after the date
  ``h`` steps later: ``open after t+h / open after t - 1``;
- the steps are those of one :class:`SharedClock` for the whole universe,
  so sampling every ``k`` steps gives periods that follow each other and
  never overlap, whatever days a name trades on;
- nothing after the last bar given is read (P12), so the last dates have no
  return, and neither has a name that did not open in between;
- an open of zero or less is no price, so it gives no return.

**The clock.** Names that trade on one kind of calendar use every stamp any
of them has. In a universe that mixes names that rest at the weekend with
names that never do (stocks and crypto), a stamp counts only when the ones
that rest trade too, so every name can be ranked on every date.

:mod:`stonks.lab.survival.event_study` asks what a name earned over its own
next ``h`` bars instead, and passes no clock.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from stonks.features.price_adjustment import SeriesAdjustment

__all__ = [
    "NoSharedTimeError",
    "SharedClock",
    "TickerBars",
    "all_stamps",
    "bars_by_ticker",
    "forward_returns_on",
    "shared_clock",
]

#: A name with more of its bars than this on a Saturday or Sunday trades
#: through the weekend. Crypto has two in seven there, and a stray vendor
#: bar or a futures open on Sunday evening stays far below.
_WEEKEND_SHARE = 0.1


class NoSharedTimeError(ValueError):
    """The names never have a bar at the same time."""

    def __init__(self) -> None:
        super().__init__(
            "some names trade through the weekend and the others do not, and their bars "
            "never start at the same time, so they cannot be ranked together; use daily "
            "bars or test each group alone"
        )


@dataclass(frozen=True)
class TickerBars:
    """One ticker's bars inside a window: timestamps and adjusted opens."""

    timestamps: pd.DatetimeIndex
    opens: np.ndarray


@dataclass(frozen=True)
class SharedClock:
    stamps: pd.DatetimeIndex
    #: Names that rest at the weekend and names that do not, together.
    mixed: bool = False

    def sampled(self, every: int) -> pd.DatetimeIndex:
        """Every ``every``-th stamp."""
        return pd.DatetimeIndex(self.stamps[::every])


def bars_by_ticker(frame: pd.DataFrame, actions: Any) -> dict[str, TickerBars]:
    """The bars of each ticker of ``frame`` (``ticker, timestamp, open,
    close, adj_close``) with opens back-adjusted for splits and dividends,
    so ratios of opens are total returns."""
    out: dict[str, TickerBars] = {}
    for ticker, bars in frame.groupby("ticker", sort=False):
        bars = bars.sort_values("timestamp").reset_index(drop=True)
        adjusted = SeriesAdjustment.build(bars, actions.for_ticker(str(ticker))).apply(
            bars, 0, len(bars)
        )
        opens = adjusted["open"].to_numpy(dtype=float)
        opens = np.where(opens > 0, opens, np.nan)
        out[str(ticker)] = TickerBars(pd.DatetimeIndex(pd.to_datetime(bars["timestamp"])), opens)
    return out


def all_stamps(bars: Iterable[TickerBars]) -> pd.DatetimeIndex:
    """Every stamp at which any of ``bars`` has one, in order."""
    stamps = [tb.timestamps for tb in bars]
    if not stamps:
        return pd.DatetimeIndex([])
    return pd.DatetimeIndex(stamps[0].append(stamps[1:]).unique().sort_values())


def shared_clock(bars: Mapping[str, TickerBars]) -> SharedClock:
    """The clock of a universe (module doc). Raises
    :class:`NoSharedTimeError` when no stamp suits every name."""
    traded = [tb for tb in bars.values() if len(tb.timestamps)]
    rests = [tb for tb in traded if _weekend_share(tb.timestamps) <= _WEEKEND_SHARE]
    always = [tb for tb in traded if _weekend_share(tb.timestamps) > _WEEKEND_SHARE]
    stamps = all_stamps(traded)
    if not rests or not always:
        return SharedClock(stamps)
    working = all_stamps(rests)
    # before the first and after the last resting name every stamp counts
    beside = (stamps >= working[0]) & (stamps <= working[-1])
    others = all_stamps(always)
    meanwhile = others[(others >= working[0]) & (others <= working[-1])]
    if len(meanwhile) and not meanwhile.isin(working).any():
        raise NoSharedTimeError
    return SharedClock(pd.DatetimeIndex(stamps[stamps.isin(working) | ~beside]), mixed=True)


def _weekend_share(stamps: pd.DatetimeIndex) -> float:
    return float((np.asarray(stamps.day_of_week) >= 5).mean())


def forward_returns_on(
    bars: Mapping[str, TickerBars],
    horizons: Sequence[int],
    dates: pd.DatetimeIndex,
    columns: Sequence[str],
    clock: SharedClock | None = None,
) -> dict[int, pd.DataFrame]:
    """``{h: frame}`` of forward returns (module doc), one row per date and
    one column per ticker. A name has none on a date it has no bar. The
    steps are those of ``clock``, or each name's own bars without one."""
    out = {h: np.full((len(dates), len(columns)), np.nan) for h in horizons}
    for j, ticker in enumerate(columns):
        tb = bars.get(ticker)
        if tb is None or not len(tb.timestamps):
            continue
        steps = tb.timestamps if clock is None else clock.stamps
        at = steps.get_indexer(dates)
        here = tb.timestamps.get_indexer(dates) >= 0
        entry = tb.timestamps.searchsorted(dates, side="right")
        for h in horizons:
            known = np.nonzero(here & (at >= 0) & (at + h < len(steps)))[0]
            leave = tb.timestamps.searchsorted(steps[at[known] + h], side="right")
            ok = (leave < len(tb.opens)) & (leave > entry[known])
            rows = known[ok]
            out[h][rows, j] = tb.opens[leave[ok]] / tb.opens[entry[rows]] - 1.0
    return {h: pd.DataFrame(v, index=dates, columns=list(columns)) for h, v in out.items()}
