"""Whether an exchange is open, and when that changes.

The answer carries both the next open and the next close, so a page that
stays open can flip the state on its own when the time comes. Sessions that
touch (crypto days, the currency week) count as one stretch: midnight is not
a close there. A lunch break is not modelled, so Hong Kong and Shanghai read
as open through it.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from stonks.app.serialize import UtcDatetime
from stonks.logging import get_logger
from stonks.scheduling.calendar import (
    AlwaysOpenCalendar,
    MarketCalendar,
    Session,
    UnknownCalendarError,
    calendar_for_exchange,
    calendar_for_ticker,
    ensure_utc,
)

_log = get_logger("stonks.today")

#: Days read around now: enough for the longest closures and the usual close.
_BACK_DAYS = 21
_AHEAD_DAYS = 21


class ExchangeState(BaseModel):
    calendar: str = Field(description="The calendar name: an exchange code such as XNYS, or 24/7.")
    instruments: int = Field(default=0, description="Followed instruments that trade there.")
    is_open: bool
    always_open: bool = Field(description="Never closes (crypto). It has no times then.")
    opens_at: UtcDatetime | None = Field(description="The next time it opens.")
    closes_at: UtcDatetime | None = Field(description="The next time it closes.")
    early_close: bool = Field(
        description="The session that is on, or the next one today, ends before the usual time."
    )
    holiday: bool = Field(description="Closed today on a day it normally trades.")
    time_zone: str


def exchange_state(calendar: MarketCalendar, now: datetime) -> ExchangeState | None:
    """The state of ``calendar`` at ``now``, or ``None`` when it does not
    cover that time."""
    now = ensure_utc(now)
    if isinstance(calendar, AlwaysOpenCalendar):
        return ExchangeState(
            calendar=calendar.name,
            is_open=True,
            always_open=True,
            opens_at=None,
            closes_at=None,
            early_close=False,
            holiday=False,
            time_zone=calendar.time_zone,
        )
    zone = ZoneInfo(calendar.time_zone)
    today = now.astimezone(zone).date()
    try:
        sessions = calendar.sessions(
            today - timedelta(days=_BACK_DAYS), today + timedelta(days=_AHEAD_DAYS)
        )
        regular_day = calendar.is_regular_weekday(today)
    except ValueError:
        return None
    stretches = _joined(sessions)
    opens = next((start for start, _ in stretches if start > now), None)
    closes = next((end for _, end in stretches if end > now), None)
    if opens is None and closes is None:
        return None
    is_open = any(start <= now < end for start, end in stretches)
    current = next((s for s in sessions if s.close > now and s.date <= today), None)
    return ExchangeState(
        calendar=calendar.name,
        is_open=is_open,
        always_open=False,
        opens_at=opens,
        closes_at=closes,
        early_close=current is not None and _ends_early(current, sessions, zone),
        holiday=regular_day and all(s.date != today for s in sessions) and not is_open,
        time_zone=calendar.time_zone,
    )


def exchange_states(
    tickers: Sequence[str],
    asset_classes: Mapping[str, str],
    now: datetime,
    *,
    fallback: Sequence[str],
    limit: int,
) -> list[ExchangeState]:
    """The exchanges ``tickers`` trade on, the most used first. A person who
    follows nothing sees the ``fallback`` exchanges (codes such as ``US``)."""
    used: Counter[str] = Counter()
    calendars: dict[str, MarketCalendar] = {}
    for ticker in tickers:
        try:
            calendar = calendar_for_ticker(ticker, asset_classes.get(ticker))
        except (UnknownCalendarError, ValueError):
            continue
        used[calendar.name] += 1
        calendars.setdefault(calendar.name, calendar)
    if not calendars:
        for code in fallback:
            try:
                calendar = calendar_for_exchange(code)
            except (UnknownCalendarError, ValueError):
                _log.warning("today.unknown_exchange", exchange=code)
                continue
            calendars.setdefault(calendar.name, calendar)
    order = sorted(calendars, key=lambda name: -used[name])[:limit]
    states = [(name, exchange_state(calendars[name], now)) for name in order]
    return [s.model_copy(update={"instruments": used[name]}) for name, s in states if s]


def _joined(sessions: Sequence[Session]) -> list[tuple[datetime, datetime]]:
    """Open stretches: sessions that touch become one."""
    out: list[tuple[datetime, datetime]] = []
    for s in sessions:
        if out and s.open <= out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], s.close))
        else:
            out.append((s.open, s.close))
    return out


def _ends_early(session: Session, sessions: Sequence[Session], zone: ZoneInfo) -> bool:
    """Whether ``session`` closes before the usual local time of the others."""

    def local(s: Session) -> time:
        return s.close.astimezone(zone).time()

    usual = Counter(local(s) for s in sessions if s.date != session.date).most_common(1)
    if not usual:
        return False
    mine, theirs = local(session), usual[0][0]
    # a close at midnight is the end of the day, not its start
    return mine != time.min and (theirs == time.min or mine < theirs)
