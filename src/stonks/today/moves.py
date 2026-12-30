"""What moved, how unusual that is, and what was dated between the two closes.

A move is the change between the last two stored closes (adjusted, so a split
or a dividend is not a move). "Usual" is the average size of the daily change
over the sessions before it, so 4 % can be a quiet day for one instrument and
a big one for another.

The facts around a move are events that were already out before its last close
and after the close before that one: a report, a filing, an ex-dividend date,
a headline. They are dated facts that may explain it. Nothing here claims one
of them did.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal

import pandas as pd
from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime, as_utc
from stonks.calendars.models import DividendEvent, EarningsEvent, FilingEvent, NewsItem
from stonks.ingest.calendar_schemas import ReportTiming
from stonks.scheduling.calendar import MarketCalendar
from stonks.today.closes import day_of, usable_closes
from stonks.today.headlines import https_link, plain

#: Sessions a usual day needs before it says anything: a week of them.
MIN_USUAL_DAYS = 5
#: For the order only: the usual day of an instrument with too few days to
#: say, and the smallest one that counts.
TYPICAL_DAY = 0.02
CALM_DAY = 0.0025
#: Calendar days between two closes that still make one move. The longest
#: holiday closures (Lunar New Year) are shorter, so more is a hole in the data.
MAX_CLOSE_GAP_DAYS = 14
#: The 8-K items that only carry the results themselves.
RESULTS_ITEMS = frozenset({"2.02", "7.01", "9.01"})
#: Item names listed for one filing.
MAX_ITEMS = 2

ReasonKind = Literal["earnings", "filing", "dividend", "news"]


@dataclass(frozen=True)
class Move:
    """The change between an instrument's last two closes."""

    ticker: str
    previous_day: date
    day: date
    last: float
    change: float
    #: The average size of a daily change before this one (0.012 = 1.2 %).
    usual: float | None


def unusualness(move: Move) -> float:
    """How many of its own usual days ``move`` is worth, to put the ones that
    stand out first. An instrument that hardly ever moves counts as moving a
    little, so rounding on near cash never leads the list."""
    usual = TYPICAL_DAY if move.usual is None else move.usual
    return abs(move.change) / max(usual, CALM_DAY)


class MoveReason(BaseModel):
    """A dated fact between the two closes. It may explain the move."""

    kind: ReasonKind
    day: date
    #: When it came out, when the source gives a time.
    at: UtcDatetime | None = None
    #: Earnings: whether the result itself is stored. False: only its date is
    #: known, so nobody may read the row as "results are out".
    reported: bool = False
    #: Earnings: before, during or after the session, and how far the result
    #: was from the estimate, in percent.
    timing: ReportTiming | None = None
    surprise_percent: float | None = None
    #: Dividend: the amount a share.
    amount: float | None = None
    currency: str | None = None
    #: Filing: what each item announces.
    items: list[str] = []
    #: News: the headline and who wrote it.
    title: str | None = None
    source_name: str | None = None
    url: str | None = Field(default=None, description="An https link, else null.")


def measure_moves(closes: pd.DataFrame, *, usual_days: int) -> dict[str, Move]:
    """One :class:`Move` for each ticker with two usable closes. ``closes``
    holds ``ticker``, ``date`` and ``close``."""
    if closes.empty:
        return {}
    frame = usable_closes(closes)
    out: dict[str, Move] = {}
    for ticker, group in frame.groupby("ticker", sort=False):
        if len(group) < 2:
            continue
        prices = group["close"].astype(float)
        changes = (prices / prices.shift(1) - 1.0).iloc[1:]
        before = changes.iloc[:-1].tail(usual_days).abs()
        out[str(ticker)] = Move(
            ticker=str(ticker),
            previous_day=day_of(group["date"].iloc[-2]),
            day=day_of(group["date"].iloc[-1]),
            last=float(prices.iloc[-1]),
            change=float(changes.iloc[-1]),
            usual=float(before.mean()) if len(before) >= MIN_USUAL_DAYS else None,
        )
    return out


def recent_moves(moves: dict[str, Move], *, max_gap_days: int) -> dict[str, Move]:
    """The moves that belong to the newest session or close to it. A ticker
    whose price stopped before that has none, and so has one whose two closes
    lie so far apart that prices between them are missing."""
    if not moves:
        return {}
    edge = max(m.day for m in moves.values()) - timedelta(days=max_gap_days)
    return {
        t: m
        for t, m in moves.items()
        if m.day >= edge and (m.day - m.previous_day).days <= MAX_CLOSE_GAP_DAYS
    }


def move_window(move: Move, calendar: MarketCalendar | None) -> tuple[datetime, datetime]:
    """The time between the two closes of ``move``: ``(after, until]``.
    Without a calendar, the whole days after the previous one."""
    after = _midnight(move.previous_day + timedelta(days=1))
    until = _midnight(move.day + timedelta(days=1))
    if calendar is None:
        return after, until
    try:
        first, last = calendar.session(move.previous_day), calendar.session(move.day)
    except ValueError:  # outside the range the calendar covers
        return after, until
    return (first.close if first else after), (last.close if last else until)


def move_reasons(
    move: Move,
    *,
    after: datetime,
    until: datetime,
    earnings: Sequence[EarningsEvent] = (),
    dividends: Sequence[DividendEvent] = (),
    filings: Sequence[FilingEvent] = (),
    news: Sequence[NewsItem] = (),
) -> list[MoveReason]:
    """The dated facts between the two closes: at most one of each kind, the
    heaviest kind first."""
    out: list[MoveReason] = []
    reported = [e for e in earnings if _stated(e) and _reported_between(e, move)]
    if reported:
        e = reported[-1]
        out.append(
            MoveReason(
                kind="earnings",
                day=e.report_date,
                reported=_is_out(e),
                timing=e.before_after_market,
                surprise_percent=e.surprise_percent,
            )
        )
    # The lake stores the acceptance time without an offset, in UTC.
    filed = [
        (as_utc(f.accepted_at), f)
        for f in filings
        if after < as_utc(f.accepted_at) <= until
        and not (reported and set(f.items) <= RESULTS_ITEMS)
    ]
    if filed:
        accepted, f = filed[-1]
        names = [
            name
            for code, name in zip(f.items, f.item_names, strict=False)
            if code != "9.01" or len(f.items) == 1
        ]
        out.append(
            MoveReason(
                kind="filing",
                day=accepted.date(),
                at=accepted,
                items=names[:MAX_ITEMS],
                url=https_link(f.url),
            )
        )
    for d in dividends:
        if move.previous_day < d.ex_date <= move.day:
            out.append(
                MoveReason(kind="dividend", day=d.ex_date, amount=d.amount, currency=d.currency)
            )
            break
    told = [n for n in news if after < n.published_at <= until and plain(n.title)]
    if told:
        n = max(told, key=lambda item: item.published_at)
        out.append(
            MoveReason(
                kind="news",
                day=n.published_at.date(),
                at=n.published_at,
                title=plain(n.title),
                source_name=plain(n.source_name or "", 80) or None,
                url=https_link(n.url),
            )
        )
    return out


def _stated(event: EarningsEvent) -> bool:
    """Whether the report's day is more than the source's own estimate. A
    guessed day without a result says nothing about what happened on it."""
    return event.date_status != "estimated" or _is_out(event)


def _is_out(event: EarningsEvent) -> bool:
    return event.eps_actual is not None or event.surprise_percent is not None


def _reported_between(event: EarningsEvent, move: Move) -> bool:
    """Whether the report was out before the move's close and after the one
    before it. A report without a time on the edge days still counts: its
    date is shown, so nobody is misled about when it came."""
    day, timing = event.report_date, event.before_after_market
    if day == move.previous_day:
        return timing in ("after", None)
    if day == move.day:
        return timing != "after"
    return move.previous_day < day < move.day


def _midnight(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=UTC)
