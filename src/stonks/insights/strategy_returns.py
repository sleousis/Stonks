"""The return of each strategy a portfolio follows (REQ-LEAD-GAP-7).

A strategy's **sleeve** on a day is what it owns: per ticker, the held
quantity times the strategy's share of it (``position_attribution``,
REQ-PORT-PNL-6). Its day return is what the sleeve it held at the close
before earned at today's close:

``r_t = sum(q_{t-1} * (P_t - P_{t-1})) / sum(q_{t-1} * P_{t-1})``

Money that moves into or out of a sleeve (a buy, a sell, a deposit spent
on it) changes the holdings, never a day return, so the chained returns
are a time-weighted return as :func:`stonks.insights.returns.twr` is for a
whole book. Trading costs and the price a trade got inside a day stay in
the whole book's return.

From the day returns: the time-weighted return, the yearly return (only
over a year or more, never annualized below it, REQ-BOOKS-PNL-8), the
Sharpe ratio (252 sessions a year, no risk-free rate) and the worst drop
from a peak.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date

from stonks.insights.returns import ANNUALIZE_MIN_DAYS, Flow, twr

#: Sessions in a year, for the Sharpe ratio.
SESSIONS_PER_YEAR = 252


@dataclass(frozen=True)
class StrategyPerformance:
    first: date | None
    last: date | None
    sessions: int
    #: Time-weighted return over the whole range (0.08 = +8%).
    twr: float | None
    #: Per year, ``None`` below a year (never annualized).
    yearly: float | None
    sharpe: float | None
    #: The worst fall from a peak (-0.1 = 10% down), 0 when it never fell.
    worst_drop: float | None


def performance(
    returns: Sequence[tuple[date, float]], start: date | None = None
) -> StrategyPerformance:
    """The four numbers of day returns ``(day, r)``, oldest first.
    ``start``: the day before the first return (its base), for the span."""
    if not returns:
        return StrategyPerformance(start, start, 0, None, None, None, None)
    growth = peak = 1.0
    worst = 0.0
    for _, r in returns:
        growth *= 1.0 + r
        peak = max(peak, growth)
        worst = min(worst, growth / peak - 1.0)
    first = start or returns[0][0]
    last = returns[-1][0]
    days = (last - first).days
    total = growth - 1.0
    yearly = growth ** (365.0 / days) - 1.0 if days >= ANNUALIZE_MIN_DAYS and growth > 0 else None
    values = [r for _, r in returns]
    sharpe: float | None = None
    if len(values) >= 2:
        mean = sum(values) / len(values)
        std = math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))
        sharpe = mean / std * math.sqrt(SESSIONS_PER_YEAR) if std > 0 else None
    return StrategyPerformance(first, last, len(values), total, yearly, sharpe, worst)


def returns_from_values(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> list[tuple[date, float]] | None:
    """Day returns of a sleeve's values with the money moved in or out
    taken out (a flow lands at the start of its day). ``None`` when a base
    is not positive."""
    out: list[tuple[date, float]] = []
    for prev, cur in zip(points, points[1:], strict=False):
        step = twr([prev, cur], flows)
        if step is None:
            return None
        out.append((cur[0], step))
    return out


def sleeve_returns(
    holdings: Mapping[date, Mapping[str, float]],
    closes: Mapping[str, Mapping[date, float]],
) -> list[tuple[date, float]]:
    """Day returns of a sleeve from what it held at each close
    (``holdings[day][ticker]`` = quantity times share) and the closes. A
    day whose base is not positive, or a ticker without both closes, adds
    nothing."""
    days = sorted(holdings)
    out: list[tuple[date, float]] = []
    for prev, day in zip(days, days[1:], strict=False):
        base = gain = 0.0
        for ticker, quantity in holdings[prev].items():
            series = closes.get(ticker, {})
            before, now = series.get(prev), series.get(day)
            if before is None or now is None or not quantity:
                continue
            base += quantity * before
            gain += quantity * (now - before)
        if base > 0:
            out.append((day, gain / base))
    return out
