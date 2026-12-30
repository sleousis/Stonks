"""What the months kept back say, in three answers (REQ-FLOW-HONEST-9).

One run reads the practice years and the kept back months in one go, so the
strategy enters the last months with the holdings it would have had. The two
stretches are then compared by their return for the risk taken (Sharpe).

- ``too_little``: too few days or finished trades to say anything.
- ``worse``: more than one standard error below the practice years, or a loss
  after practice years that made money.
- ``same``: everything else. A year that went better is "about the same" too:
  one good year proves nothing (P7).

One year is little. Its Sharpe has a standard error near 1, so "about the
same" means "nothing here says it stopped working", and the words say so.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

import numpy as np

FinalAnswer = Literal["worse", "same", "too_little"]

#: Under these the kept back months cannot answer.
MIN_DAYS = 120
MIN_TRADES = 10
#: Standard errors below the practice years that count as worse.
WORSE_BY = 1.0


@dataclass(frozen=True)
class Stretch:
    """One of the two windows: what it made and at what risk."""

    days: int
    trades: int
    made: float
    #: Yearly, ``None`` without any movement.
    sharpe: float | None
    worst_drop: float


@dataclass(frozen=True)
class FinalCheck:
    answer: FinalAnswer
    practice: Stretch
    kept_back: Stretch
    #: Standard errors between the two, ``None`` when it cannot be worked out.
    apart: float | None


def judge(
    days: Sequence[date],
    equity: Sequence[float],
    exits: Sequence[date],
    *,
    first_kept: date,
    per_year: float,
) -> FinalCheck:
    """``days`` and ``equity`` are the account at the end of each day, and
    ``exits`` the day each finished trade ended. ``first_kept`` is the first
    day that was kept back."""
    values = np.asarray(equity, dtype=float)
    split = next((i for i, d in enumerate(days) if d >= first_kept), len(days))
    # the kept back stretch starts from the account as practice left it
    practice = _stretch(values[:split], sum(1 for d in exits if d < first_kept), per_year)
    kept = _stretch(values[max(0, split - 1) :], sum(1 for d in exits if d >= first_kept), per_year)
    apart = _apart(practice, kept, per_year)
    if kept.days < MIN_DAYS or kept.trades < MIN_TRADES or apart is None:
        return FinalCheck("too_little", practice, kept, apart)
    lost = practice.made > 0 > kept.made
    return FinalCheck("worse" if apart <= -WORSE_BY or lost else "same", practice, kept, apart)


def _stretch(values: np.ndarray, trades: int, per_year: float) -> Stretch:
    if values.size < 2:
        return Stretch(0, trades, 0.0, None, 0.0)
    returns = values[1:] / values[:-1] - 1.0
    spread = float(np.std(returns, ddof=1)) if returns.size > 1 else 0.0
    sharpe = float(np.mean(returns)) / spread * per_year**0.5 if spread > 1e-12 else None
    peak = np.maximum.accumulate(values)
    return Stretch(
        days=int(returns.size),
        trades=trades,
        made=float(values[-1] / values[0] - 1.0),
        sharpe=sharpe,
        worst_drop=float(np.min(values / peak - 1.0)),
    )


def _apart(practice: Stretch, kept: Stretch, per_year: float) -> float | None:
    if practice.sharpe is None or kept.sharpe is None or practice.days < 2 or kept.days < 2:
        return None

    def variance(s: Stretch) -> float:  # of a yearly Sharpe (Lo 2002)
        daily = (s.sharpe or 0.0) / per_year**0.5
        return (1 + 0.5 * daily**2) / s.days * per_year

    return (kept.sharpe - practice.sharpe) / (variance(practice) + variance(kept)) ** 0.5


def day_ends(report: Any) -> tuple[list[date], list[float]]:
    """The account at the end of each day of a backtest report."""
    ends: dict[date, float] = {}
    for stamp, value in zip(report.equity_dates, report.equity_curve, strict=True):
        ends[stamp.date() if hasattr(stamp, "date") else stamp] = float(value)
    kept = sorted(ends)
    return kept, [ends[d] for d in kept]
