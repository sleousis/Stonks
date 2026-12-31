"""Which feed of a stream has gone silent.

A source can keep several connections, one per feed (US trades, crypto,
currencies). They fail one at a time, and a live one must not hide a dead
one. :class:`FeedWatch` judges each on its own:

- Silence is time spent waiting for the source, not time on the clock. A
  reader that was busy for a minute heard nothing either, and that is not
  the feed's fault.
- A feed is silent when nothing came for ``after`` while a market of its
  tickers was open the whole time. The night before the open does not count.
- With several feeds each verdict waits twice as long for the next one, up
  to five times ``after``, since it reconnects them all. A feed that just
  trades rarely must not keep interrupting the others. An hour without a
  verdict, or the close of its market, brings the first wait back.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Protocol

from stonks.scheduling.calendar import (
    NO_OPENING,
    CalendarRangeError,
    UnknownCalendarError,
    calendar_for_ticker,
)

#: The longest wait between two verdicts on one feed, in times ``after``.
_MAX_PATIENCE = 5
#: Listening this long without a verdict brings a feed's first wait back.
_FORGET_SECONDS = 3600.0
#: How often a silent feed's closed market is looked at again.
_CLOSED_LOOK_SECONDS = 1.0


class _SessionLike(Protocol):
    @property
    def open(self) -> datetime: ...

    @property
    def close(self) -> datetime: ...


class MarketHours(Protocol):
    """What the stream asks a market calendar (``scheduling.calendar``)."""

    def is_open_at(self, when: datetime) -> bool: ...

    def session(self, day: date) -> _SessionLike | None: ...


def ticker_hours(default: MarketHours) -> Callable[[str], MarketHours]:
    """A ticker's own exchange calendar, ``default`` when none is known."""

    def of(ticker: str) -> MarketHours:
        try:
            return calendar_for_ticker(ticker)
        except UnknownCalendarError:
            return default

    return of


def session_hours(default: MarketHours) -> Callable[[str], MarketHours]:
    """The calendar a ticker's gap is measured in: its own exchange, but
    ``default`` for a market that never closes, which has no open to measure
    a gap from."""
    own = ticker_hours(default)

    def of(ticker: str) -> MarketHours:
        hours = own(ticker)
        return default if getattr(hours, "name", None) in NO_OPENING else hours

    return of


def _open_at(hours: MarketHours, when: datetime) -> bool:
    try:
        return hours.is_open_at(when)
    except CalendarRangeError:  # a day the calendar does not know reads as closed
        return False


@dataclass
class _Feed:
    tickers: tuple[str, ...]
    hours: tuple[MarketHours, ...]
    #: The clock at its last event.
    heard_at: datetime | None = None
    #: Judge it once this much listening has passed.
    look_at: float = 0.0
    #: Judged silent, and nothing came since.
    silent: bool = False
    #: Verdicts so far, and the listening time of the last one.
    verdicts: int = 0
    judged_at: float = 0.0


class FeedWatch:
    def __init__(
        self,
        feeds: Mapping[str, Sequence[str]],
        *,
        after: timedelta,
        hours_of: Callable[[str], MarketHours | None],
    ) -> None:
        self._after = after
        self._listened = 0.0
        self._feeds: dict[str, _Feed] = {}
        for name, tickers in feeds.items():
            hours = [h for h in map(hours_of, tickers) if h is not None]
            self._feeds[name] = _Feed(tuple(tickers), tuple(dict.fromkeys(hours)))

    @property
    def several(self) -> bool:
        return len(self._feeds) > 1

    @property
    def silent(self) -> list[str]:
        """The feeds judged silent that sent nothing since."""
        return [name for name, feed in self._feeds.items() if feed.silent]

    def tickers(self, name: str) -> tuple[str, ...]:
        return self._feeds[name].tickers

    def heard_at(self, name: str) -> datetime | None:
        return self._feeds[name].heard_at

    def restart(self) -> None:
        """A new connection: every feed gets its full wait again."""
        for feed in self._feeds.values():
            feed.look_at = self._listened + self._patience(feed).total_seconds()

    def waited(self, seconds: float) -> None:
        """The source was asked and took ``seconds`` to answer."""
        self._listened += seconds

    def heard(self, name: str, now: datetime) -> None:
        """An event of feed ``name`` came."""
        feed = self._feeds.get(name)
        if feed is not None:
            feed.heard_at = now
            feed.silent = False
            if self._listened - feed.judged_at >= _FORGET_SECONDS:
                feed.verdicts = 0
            feed.look_at = self._listened + self._patience(feed).total_seconds()

    def judge(self, now: datetime) -> list[str]:
        """The feeds that have just been silent for too long."""
        found: list[str] = []
        for name, feed in self._feeds.items():
            if self._listened <= feed.look_at:
                continue
            since = now - self._patience(feed)
            if any(_open_at(h, now) and _open_at(h, since) for h in feed.hours):
                feed.silent = True
                feed.verdicts += 1
                feed.judged_at = self._listened
                found.append(name)
            else:  # nothing is expected from a closed market
                feed.silent = False
                feed.verdicts = 0
                feed.look_at = self._listened + _CLOSED_LOOK_SECONDS
        return found

    def _patience(self, feed: _Feed) -> timedelta:
        if not self.several:
            return self._after
        return self._after * min(2**feed.verdicts, _MAX_PATIENCE)
