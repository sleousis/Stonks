"""Time-weighted and money-weighted returns (roadmap 20.5).

A plain change in value counts a deposit as profit. These returns take the
external cash flows out:

- **Flows** are deposits (positive) and withdrawals (negative) only.
  Dividends, interest and fees stay inside the return: they are what the
  book earned or paid, not money a person moved.
- **Convention:** a flow lands at the start of its day, so that day's value
  already holds it. The sub-period return of day ``t`` is
  ``V_t / (V_{t-1} + F_t) - 1``. A flow dated before the first value, or on
  it, is part of the starting capital and not a flow inside the range.
- **Time-weighted (TWR):** the sub-period returns chained,
  ``prod(1 + r_t) - 1``. It measures the investment decisions, whatever the
  timing and size of the flows.
- **Money-weighted (MWR):** the internal rate of return (XIRR, 365-day
  years) of the starting value, the flows and the ending value. It measures
  what the person's money earned, timing included. Over a range of a year
  or more it is the rate per year. Over a shorter range it is never
  annualized (GIPS, REQ-BOOKS-PNL-8): it is the plain rate over the range,
  ``(1 + r) ** (days / 365) - 1``.

Both are pure: values and flows in, a number (or ``None``) out.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from scipy.optimize import brentq

#: Largest and smallest annual rate the XIRR search looks at.
_RATE_LOW, _RATE_HIGH = -0.9999, 1e6

#: Days a range must span before a return is shown per year (REQ-BOOKS-PNL-8).
ANNUALIZE_MIN_DAYS = 365


@dataclass(frozen=True)
class Flow:
    day: date
    #: Positive: money in (deposit). Negative: money out (withdrawal).
    amount: float
    #: ``False``: cash went up at the broker with no listed reason
    #: (:mod:`stonks.insights.unconfirmed`). It is out of the return and is
    #: not called a deposit.
    confirmed: bool = True


def flows_by_day(flows: Sequence[Flow]) -> dict[date, float]:
    out: dict[date, float] = {}
    for f in flows:
        out[f.day] = out.get(f.day, 0.0) + f.amount
    return out


def net_flows(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> float:
    """Sum of the confirmed flows strictly after the first value and up to
    the last: deposits less withdrawals."""
    return sum(f.amount for f in _inside(points, flows) if f.confirmed)


def unconfirmed(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> list[Flow]:
    """The flows inside ``points`` not confirmed as deposits. A return over
    them is not final."""
    return [f for f in _inside(points, flows) if not f.confirmed]


def value_change(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> float:
    """The change over ``points`` with every flow taken out, confirmed or
    not: money a person moved is never profit."""
    if len(points) < 2:
        return 0.0
    return points[-1][1] - points[0][1] - sum(f.amount for f in _inside(points, flows))


def _inside(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> list[Flow]:
    if not points:
        return []
    start, end = points[0][0], points[-1][0]
    return [f for f in flows if start < f.day <= end]


def twr(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> float | None:
    """Time-weighted return over ``points`` (``(day, value)``, oldest first).
    ``None`` with fewer than two values or when a base is not positive."""
    if len(points) < 2:
        return None
    by_day = flows_by_day(flows)
    growth = 1.0
    prev_day, prev_value = points[0]
    for day, value in points[1:]:
        # every flow between the previous value and this one lands today
        flow = sum(a for d, a in by_day.items() if prev_day < d <= day)
        base = prev_value + flow
        if base <= 0:
            return None
        growth *= value / base
        prev_day, prev_value = day, value
    return growth - 1.0


def mwr_is_annualized(points: Sequence[tuple[date, float]]) -> bool | None:
    """Whether :func:`mwr` over ``points`` is a rate per year (a range of
    365 days or more) or the plain rate over the range. ``None`` with fewer
    than two values."""
    if len(points) < 2:
        return None
    return (points[-1][0] - points[0][0]).days >= ANNUALIZE_MIN_DAYS


def mwr(points: Sequence[tuple[date, float]], flows: Sequence[Flow]) -> float | None:
    """Money-weighted return (XIRR): per year over a range of a year or
    more, else the plain rate over the range (see
    :func:`mwr_is_annualized`). ``None`` with fewer than two values, a
    range shorter than a day, a non-positive start, or no root."""
    if len(points) < 2:
        return None
    (start, v0), (end, v1) = points[0], points[-1]
    if v0 <= 0 or end <= start:
        return None
    cash: list[tuple[float, float]] = [(0.0, -v0)]
    for f in flows:
        if start < f.day <= end:
            cash.append(((f.day - start).days / 365.0, -f.amount))
    cash.append(((end - start).days / 365.0, v1))

    def npv(rate: float) -> float:
        return sum(amount / (1.0 + rate) ** t for t, amount in cash)

    try:
        low, high = npv(_RATE_LOW), npv(_RATE_HIGH)
    except (OverflowError, ZeroDivisionError):
        return None
    if low * high > 0:
        return None
    try:
        root: Any = brentq(npv, _RATE_LOW, _RATE_HIGH, xtol=1e-12, maxiter=500)
    except (ValueError, RuntimeError, OverflowError):  # pragma: no cover - guarded above
        return None
    rate = float(root)
    days = (end - start).days
    if days >= ANNUALIZE_MIN_DAYS:
        return rate
    try:
        return (1.0 + rate) ** (days / 365.0) - 1.0
    except OverflowError:  # pragma: no cover - a rate past the float range
        return None


def twr_since(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow], start: date | None
) -> float | None:
    """TWR from the last value on or before ``start`` to the latest value."""
    if start is None:
        return None
    window = [p for p in points if p[0] >= start]
    before = [p for p in points if p[0] <= start]
    if before and (not window or window[0][0] != before[-1][0]):
        window = [before[-1], *window]
    return twr(window, flows)


def monthly_twr(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> list[tuple[str, float | None]]:
    """Time-weighted return of each calendar month, ``("YYYY-MM", r)``
    oldest first. A month runs from the last value of the month before
    (the first month from its first value) to its own last value, so a
    deposit inside it is never counted as profit. ``None`` for a month
    whose return cannot be measured (one value only, or a base that is not
    positive)."""
    months: dict[str, list[tuple[date, float]]] = {}
    for p in points:
        months.setdefault(p[0].strftime("%Y-%m"), []).append(p)
    out: list[tuple[str, float | None]] = []
    prev: tuple[date, float] | None = None
    for key, rows in months.items():
        window = rows if prev is None else [prev, *rows]
        out.append((key, twr(window, flows)))
        prev = rows[-1]
    return out


def month_window(points: Sequence[tuple[date, float]], month: str) -> tuple[date, date] | None:
    """The first and last date :func:`monthly_twr` covers for ``month``:
    the last value of the month before (or the first value) to the month's
    last value. ``None`` without two values."""
    inside = [d for d, _ in points if d.strftime("%Y-%m") == month]
    before = [d for d, _ in points if d.strftime("%Y-%m") < month]
    window = [*before[-1:], *inside]
    return (window[0], window[-1]) if inside and len(window) > 1 else None


def twr_index(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> list[tuple[date, float]] | None:
    """The growth of 1 over ``points`` with the flows taken out, the series
    :func:`twr` ends on. ``None`` when a base is not positive."""
    if not points:
        return []
    out = [(points[0][0], 1.0)]
    for prev, cur in zip(points, points[1:], strict=False):
        step = twr([prev, cur], flows)
        if step is None:
            return None
        out.append((cur[0], out[-1][1] * (1.0 + step)))
    return out


def largest_drawdown(
    points: Sequence[tuple[date, float]], flows: Sequence[Flow]
) -> tuple[float, date, date] | None:
    """The worst fall from a peak of :func:`twr_index`, with the peak and
    the low day: a withdrawal is never a loss. ``(0, day, day)`` when it
    never fell, ``None`` with fewer than two values."""
    index = twr_index(points, flows)
    if index is None or len(index) < 2:
        return None
    peak_day, peak = index[0]
    worst = (0.0, peak_day, peak_day)
    for day, value in index:
        if value > peak:
            peak_day, peak = day, value
        fall = value / peak - 1.0 if peak > 0 else 0.0
        if fall < worst[0]:
            worst = (fall, peak_day, day)
    return worst


def as_flows(amounts: Mapping[date, float]) -> list[Flow]:
    return [Flow(d, a) for d, a in sorted(amounts.items())]
