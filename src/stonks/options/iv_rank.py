"""IV rank and IV percentile of one underlying over a lookback
(REQ-ADV-OPTVIEW-7, docs/design/options.md s9).

Both read a daily at-the-money implied vol history, ``(day, vol)`` pairs,
point in time: only days on or before ``as_of`` and inside the lookback.

- IV rank: where today's vol sits between the lookback's low and high, 0
  to 100. ``None`` when the low and high are the same.
- IV percentile: the share of the other lookback days whose vol was below
  today's, 0 to 100.

Research only: nothing here trades.
"""

from __future__ import annotations

import math
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date, timedelta

#: The lookback most traders quote IV rank over (one year of calendar days).
DEFAULT_LOOKBACK_DAYS = 365
#: Fewer days than this in the lookback give no rank.
DEFAULT_MIN_DAYS = 20


@dataclass(frozen=True)
class IvRank:
    #: The last day with a vol on or before ``as_of``, and that vol.
    day: date
    current: float
    low: float
    high: float
    rank: float | None
    percentile: float
    #: Days with a vol inside the lookback, today included.
    days: int
    lookback_days: int


def iv_rank(
    history: Iterable[tuple[date, float]],
    *,
    as_of: date,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    min_days: int = DEFAULT_MIN_DAYS,
) -> IvRank | None:
    """IV rank and percentile on ``as_of`` (see the module doc), or ``None``
    when the lookback holds fewer than ``min_days`` vols."""
    start = as_of - timedelta(days=lookback_days)
    window = sorted((d, v) for d, v in history if start < d <= as_of and math.isfinite(v) and v > 0)
    if not window or len(window) < max(min_days, 1):
        return None
    day, current = window[-1]
    vols = [v for _, v in window]
    low, high = min(vols), max(vols)
    others = vols[:-1]
    below = sum(1 for v in others if v < current)
    return IvRank(
        day=day,
        current=current,
        low=low,
        high=high,
        rank=None if high - low <= 1e-12 else (current - low) / (high - low) * 100.0,
        percentile=below / len(others) * 100.0 if others else 0.0,
        days=len(window),
        lookback_days=lookback_days,
    )
