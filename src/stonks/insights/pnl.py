"""P&L over standard periods from a book's daily values."""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Sequence
from datetime import date, timedelta

from stonks.insights.labels import return_label
from stonks.insights.models import Period, PeriodPnl
from stonks.insights.returns import Flow, net_flows, twr, unconfirmed, value_change

#: Calendar days back from the last value for each fixed period.
_DAYS: dict[Period, int] = {"1w": 7, "1m": 30, "3m": 91, "1y": 365}


def _row(
    period: Period,
    start: tuple[date, float] | None,
    end: tuple[date, float],
    points: Sequence[tuple[date, float]] = (),
    flows: Sequence[Flow] = (),
) -> PeriodPnl:
    # one snapshot is not a history: no change rather than 0 (REQ-BOOKS-PNL-14)
    if start is None or start[0] >= end[0]:
        return PeriodPnl(
            period=period,
            start_day=None,
            end_day=end[0],
            start_value=None,
            end_value=end[1],
            change=None,
            change_pct=None,
            gain=None,
        )
    change = end[1] - start[1]
    window = [p for p in points if start[0] <= p[0] <= end[0]] or [start, end]
    open_moves = unconfirmed([start, end], flows)
    value = twr(window, flows)
    return PeriodPnl(
        period=period,
        start_day=start[0],
        end_day=end[0],
        start_value=start[1],
        end_value=end[1],
        change=change,
        change_pct=change / start[1] if start[1] else None,
        gain=value_change([start, end], flows),
        net_flows=net_flows([start, end], flows),
        unconfirmed_flows=sum(f.amount for f in open_moves),
        not_final=bool(open_moves),
        twr=value,
        twr_label=None if value is None else return_label("TWR", start[0], end[0]),
    )


#: How far from the day a period starts its start value may lie, in calendar
#: days (a long weekend). The app passes ``production.pnl.DEFAULT_MAX_GAP_DAYS``
#: so every period and the headline day change follow one rule.
MAX_GAP_DAYS = 4


def period_pnl(
    points: Sequence[tuple[date, float]],
    flows: Sequence[Flow] = (),
    *,
    max_gap_days: int = MAX_GAP_DAYS,
) -> list[PeriodPnl]:
    """For each period, what the book made (``gain``: the change with
    ``flows``, the deposits and withdrawals, taken out) and its time-weighted
    return, from the last value on or before the period's start to the latest
    value. ``points`` are ``(day, value)``, oldest first.

    A period longer than the history has no start. Neither has one whose
    last value before the start is more than ``max_gap_days`` older than the
    start (for ``1d``: than the latest value): 26 days are not a week."""
    if not points:
        return []
    days = [d for d, _ in points]
    end = points[-1]

    def on_or_before(day: date) -> tuple[date, float] | None:
        i = bisect_right(days, day)
        if not i or (day - days[i - 1]).days > max_gap_days:
            return None
        return points[i - 1]

    def row(period: Period, start: tuple[date, float] | None) -> PeriodPnl:
        return _row(period, start, end, points, flows)

    before = points[-2] if len(points) > 1 else None
    if before is not None and (end[0] - before[0]).days > max_gap_days:
        before = None
    rows = [row("1d", before)]
    for period in ("1w", "1m", "3m"):
        rows.append(row(period, on_or_before(end[0] - timedelta(days=_DAYS[period]))))
    rows.append(row("ytd", on_or_before(date(end[0].year - 1, 12, 31))))
    rows.append(row("1y", on_or_before(end[0] - timedelta(days=_DAYS["1y"]))))
    rows.append(row("inception", points[0]))
    return rows
