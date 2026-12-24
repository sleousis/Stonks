"""The volume a ticker usually trades in one minute of its session, over the
whole market (REQ-LEAD-LIVE-11).

A live feed may see one venue only, or no volume at all. A fill capped on
that volume is wrong, and so is a VWAP weighted by it. :class:`UsualVolume`
gives the median volume of the same minute after the open over the last
sessions, read from final bars only (bars the vendor's end-of-day file
wrote, never streamed ones).

- Point in time: only sessions before the asked minute's own are read.
- A minute a session did not trade counts as 0, so a quiet minute reads
  as quiet. A minute whose bar was streamed is unknown, not quiet: that
  session has no say in it.
- Fewer than ``min_sessions`` sessions that know the minute: no answer. The
  caller then keeps the volume the feed saw, which is never more than the
  market's.
"""

from __future__ import annotations

import statistics
import weakref
from collections import OrderedDict
from collections.abc import Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast

import pandas as pd

from stonks.core.interval import Interval
from stonks.logging import get_logger

_log = get_logger("stonks.features.usual_volume")

FULL = "full"
_CACHE = 512

#: ``(ticker, session) -> usual volume per minute of the session``.
#: A minute too few sessions know is ``None``.
ProfileCache = OrderedDict[tuple[str, date], dict[int, float | None] | None]


def _naive(when: datetime) -> datetime:
    return when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo is not None else when


def effective_volume(volume: float, coverage: str, usual: float | None) -> float:
    """The volume a fill or a VWAP should use for one bar: its own when it
    covers the whole market, else the usual one. A venue's volume is a part
    of the market's, so a busier minute than usual keeps its own."""
    if coverage == FULL or usual is None:
        return volume
    return max(volume, usual)


class UsualVolume:
    """Usual minute volumes from ``lake``, remembered per ticker and session."""

    def __init__(
        self,
        lake: Any,
        *,
        interval: Interval = Interval.MIN_1,
        sessions: int = 20,
        min_sessions: int = 5,
        cache: ProfileCache | None = None,
    ) -> None:
        self.lake = lake
        self.interval = interval
        self.sessions = sessions
        self.min_sessions = min_sessions
        self._minutes = interval.seconds / 60
        self._cache: ProfileCache = cache if cache is not None else OrderedDict()

    def at(self, ticker: str, start: datetime) -> float | None:
        """The usual full-market volume of the bar of ``ticker`` starting at
        ``start`` (UTC). ``None``: outside a session, or too little history."""
        found = self._session(ticker, start)
        if found is None:
            return None
        session, calendar = found
        key = (ticker, session.date)
        if key not in self._cache:
            try:
                self._cache[key] = self._profile(ticker, session, calendar)
            except Exception as exc:  # no answer, never a stopped engine
                _log.warning("usual_volume.unread", ticker=ticker, error=str(exc))
                self._cache[key] = None
            while len(self._cache) > _CACHE:
                self._cache.popitem(last=False)
        profile = self._cache[key]
        if profile is None:
            return None
        return profile.get(self._slot(start, session.open), 0.0)

    # ---- internals ------------------------------------------------------------------

    def _slot(self, start: datetime, open_: datetime) -> int:
        at, first = _naive(start), _naive(open_)
        return int((at - first).total_seconds() // (self._minutes * 60))

    def _session(self, ticker: str, at: datetime) -> tuple[Any, Any] | None:
        from stonks.scheduling.calendar import (
            CalendarRangeError,
            UnknownCalendarError,
            calendar_for_ticker,
        )

        when = at if at.tzinfo is not None else at.replace(tzinfo=UTC)
        try:
            calendar = calendar_for_ticker(ticker)
            session = calendar.session(when.date())
        except (UnknownCalendarError, CalendarRangeError):
            return None
        if session is None or not session.open <= when < session.close:
            return None
        return session, calendar

    def _profile(self, ticker: str, session: Any, calendar: Any) -> dict[int, float | None] | None:
        days: list[Any] = []
        cursor = session.date
        for _ in range(self.sessions):
            try:
                previous = calendar.previous_session(cursor)
            except (ValueError, KeyError):
                break
            days.append(previous)
            cursor = previous.date
        if not days:
            return None
        first, last = _naive(days[-1].open), _naive(days[0].close) - timedelta(seconds=1)
        frame = self.lake.get_bars(ticker, self.interval, first, last)
        if frame is None or frame.empty:
            return None
        streamed = stream_coverage(self.lake, ticker, self.interval, first, last)
        starts = pd.to_datetime(frame["timestamp"])
        volumes = _volumes(frame)
        by_day: dict[date, dict[int, float]] = {}
        opens = {d.date: (_naive(d.open), _naive(d.close)) for d in days}
        unknown: dict[date, set[int]] = {}
        for at in streamed:
            if (edges := opens.get(at.date())) is not None:
                unknown.setdefault(at.date(), set()).add(self._slot(at, edges[0]))
        for ts, volume in zip(starts, volumes, strict=True):
            at = ts.to_pydatetime()
            edges = opens.get(at.date())
            if edges is None or not edges[0] <= at < edges[1] or at in streamed:
                continue
            by_day.setdefault(at.date(), {})[self._slot(at, edges[0])] = float(volume)
        if len(by_day) < self.min_sessions:
            return None
        slots = {slot for day in (*by_day.values(), *unknown.values()) for slot in day}
        out: dict[int, float | None] = {}
        for slot in slots:
            known = [v.get(slot, 0.0) for d, v in by_day.items() if slot not in unknown.get(d, ())]
            out[slot] = statistics.median(known) if len(known) >= self.min_sessions else None
        return out


def _volumes(frame: pd.DataFrame) -> list[float]:
    """The volume column, 0 where it holds no number."""
    numbers = cast(pd.Series, pd.to_numeric(frame["volume"], errors="coerce"))
    return [float(v) for v in numbers.fillna(0.0)]


def stream_coverage(
    lake: Any, ticker: str, interval: Interval, start: datetime, end: datetime
) -> Mapping[datetime, str]:
    """The streamed bars of a series and what their volume covers, from a
    lake that knows (``{}`` from one that does not)."""
    read: Any = getattr(lake, "stream_coverage", None)
    return read(ticker, interval, start, end) if callable(read) else {}


class LakeUsualVolumes:
    """:class:`UsualVolume` answers kept per lake, which is held weakly, for
    a strategy that is handed many lakes and a new point-in-time view at
    every decision. A profile reads whole earlier sessions only, so it is
    the same at every decision of one session."""

    def __init__(self) -> None:
        self._caches: weakref.WeakKeyDictionary[Any, ProfileCache] = weakref.WeakKeyDictionary()

    def for_lake(self, lake: Any, interval: Interval) -> UsualVolume:
        raw = getattr(lake, "_lake", lake)
        try:
            cache = self._caches.setdefault(raw, OrderedDict())
        except TypeError:  # a lake that cannot be weakly referenced
            cache = OrderedDict()
        return UsualVolume(lake, interval=interval, cache=cache)


def full_volume(
    lake: Any, ticker: str, bars: pd.DataFrame, interval: Interval, usual: UsualVolume
) -> pd.DataFrame:
    """``bars`` of one series with the usual full-market volume wherever a
    streamed bar's own covers less than the whole market. The frame comes
    back as it is when nothing in it was streamed."""
    if bars.empty:
        return bars
    starts = pd.to_datetime(bars["timestamp"])
    partial = {
        at: c
        for at, c in stream_coverage(
            lake, ticker, interval, starts.min().to_pydatetime(), starts.max().to_pydatetime()
        ).items()
        if c != FULL
    }
    if not partial:
        return bars
    out = [
        effective_volume(v, partial.get(at, FULL), usual.at(ticker, at) if at in partial else None)
        for at, v in zip((s.to_pydatetime() for s in starts), _volumes(bars), strict=True)
    ]
    return bars.assign(volume=out)
