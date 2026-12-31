"""The app's one stream, shared (REQ-LEAD-LIVE-1, REQ-LEAD-INTRA-2).

The vendor counts symbols per key, so the app opens one stream and every
reader listens to it: the latest prices, the price alerts and the intraday
engine. :class:`LiveFeed` stays the same object while the host replaces the
runner behind it (a new key, a failure, the admin's switch).

:class:`EngineFeed` is what an engine inside the app gets in place of a
:class:`~stonks.streaming.runner.StreamRunner`. Events cross to the engine's
thread through a queue, so a slow decision never holds up the stream. Each
one carries the tickers that missed minutes when it arrived: a gap that is
filled later never clears a mark early (REQ-LEAD-LIVE-10).

An engine may start in the middle of a session and of a minute. The feed
keeps the minutes the stream closed so far, for its lake, and the engine
builds its own bars from the first full minute on. The minute in progress
comes to it as the stream's own closed bar.
"""

from __future__ import annotations

import queue
import threading
from collections import deque
from collections.abc import Callable, Collection, Iterator, Sequence
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import TYPE_CHECKING, Any, Self

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.stream import (
    DataEvent,
    Heartbeat,
    QuoteTick,
    StreamBar,
    StreamEvent,
    TradeTick,
    VolumeCoverage,
)
from stonks.logging import get_logger
from stonks.streaming.base import StreamContext, StreamError, StreamingSource
from stonks.streaming.health import StreamHealth

if TYPE_CHECKING:
    from datetime import datetime

    from stonks.streaming.runner import StreamRunner

_log = get_logger("stonks.streaming.feed")


@dataclass(frozen=True)
class LivePrice:
    ticker: str
    price: float
    #: When the vendor saw it (UTC).
    at: datetime
    source: str
    #: What the feed sees of the market (``core.stream.VolumeCoverage``).
    coverage: VolumeCoverage
    #: The one venue the price comes from (``Cboe``), when it is only one.
    venue: str | None = None


class LivePriceBoard:
    """The latest price per ticker, in memory only: a restart starts empty
    and nothing here ever reaches the lake. Trades count first. A ticker
    that never traded on the stream shows the middle of its last quote
    (currencies), or the last trade a broker's snapshot names. Delayed
    prices are not live and are left out."""

    def __init__(
        self,
        coverage: Callable[[str], VolumeCoverage] = lambda _t: "venue",
        venue: Callable[[str], str | None] = lambda _t: None,
    ) -> None:
        self.coverage = coverage
        self.venue = venue
        #: Counts every price, so a reader asks for what came after its last
        #: look (:meth:`since`).
        self._seq = 0
        self._seqs: dict[str, int] = {}
        self._latest: dict[str, LivePrice] = {}
        self._traded: set[str] = set()
        self._changed: set[str] = set()
        self._lock = threading.Lock()

    def on_event(self, event: StreamEvent) -> None:
        price: float | None = None
        if isinstance(event, Heartbeat) or getattr(event, "delayed", False):
            return
        if isinstance(event, TradeTick):
            price = event.price
        elif isinstance(event, QuoteTick):
            if event.ticker in self._traded:
                return
            price = event.reference
        if price is None or price <= 0:
            return
        with self._lock:
            before = self._latest.get(event.ticker)
            if before is not None and before.at > event.timestamp:
                return
            if isinstance(event, TradeTick):
                self._traded.add(event.ticker)
            self._latest[event.ticker] = LivePrice(
                event.ticker,
                price,
                event.timestamp,
                event.source,
                self.coverage(event.ticker),
                self.venue(event.ticker),
            )
            self._seq += 1
            self._seqs[event.ticker] = self._seq
            self._changed.add(event.ticker)

    def get(self, ticker: str) -> LivePrice | None:
        return self._latest.get(ticker)

    def prices(self, tickers: Sequence[str]) -> dict[str, LivePrice]:
        with self._lock:
            return {t: self._latest[t] for t in tickers if t in self._latest}

    def take_changed(self) -> list[LivePrice]:
        """The prices that moved since the last call."""
        with self._lock:
            out = [self._latest[t] for t in sorted(self._changed) if t in self._latest]
            self._changed.clear()
        return out

    def since(self, seq: int, tickers: Collection[str]) -> tuple[int, list[LivePrice]]:
        """The prices of ``tickers`` that came after ``seq``, and the number
        to ask with next time. Any number of readers may ask."""
        with self._lock:
            return self._seq, [
                self._latest[t] for t in tickers if self._seqs.get(t, 0) > seq and t in self._latest
            ]

    def clear(self) -> None:
        """Forget everything (the stream was turned off)."""
        with self._lock:
            self._latest.clear()
            self._traded.clear()
            self._seqs.clear()
            self._changed.clear()


#: Closed minutes kept per ticker: one day.
_BARS_KEPT = 24 * 60


@dataclass(frozen=True)
class _Item:
    """One thing the stream did: an event, a minute it closed or bars that
    filled a gap."""

    #: The tickers that missed minutes at that moment.
    marks: frozenset[str]
    event: StreamEvent | None = None
    closed: StreamBar | None = None
    filled: tuple[StreamBar, ...] = ()


class LiveFeed:
    def __init__(self) -> None:
        self._runner: StreamRunner | None = None
        self._listeners: list[Callable[[_Item], None]] = []
        self._bars: dict[str, deque[StreamBar]] = {}
        self.board = LivePriceBoard(self.volume_coverage, self.venue)

    def attach(self, runner: StreamRunner) -> None:
        """Listen to ``runner``, in place of any earlier one."""
        self._runner = runner
        runner.subscribers.append(self._on_event)
        runner.gap_subscribers.append(self._on_filled)
        runner.bar_subscribers.append(self._on_bar)

    def closed_bars(self, tickers: Sequence[str]) -> list[StreamBar]:
        """The minutes the stream closed since the app started, a day at
        most."""
        kept = self._bars
        return [b for t in tickers for b in list(kept.get(t, ()))]

    def detach(self) -> None:
        self._runner = None

    def volume_coverage(self, ticker: str) -> VolumeCoverage:
        runner = self._runner
        return runner.source.volume_coverage(ticker) if runner is not None else "venue"

    def venue(self, ticker: str) -> str | None:
        runner = self._runner
        return runner.source.venue(ticker) if runner is not None else None

    def health(self) -> StreamHealth | None:
        runner = self._runner
        return runner.health if runner is not None else None

    def listen(self, listener: Callable[[_Item], None]) -> Callable[[], None]:
        """Call ``listener`` for every item. Returns what ends it."""
        self._listeners = [*self._listeners, listener]

        def end() -> None:
            self._listeners = [x for x in self._listeners if x is not listener]

        return end

    def _marked(self) -> frozenset[str]:
        runner = self._runner
        return runner.marked_tickers() if runner is not None else frozenset()

    def _on_event(self, event: StreamEvent) -> None:
        self.board.on_event(event)
        if self._listeners:
            self._tell(_Item(self._marked(), event=event))

    def _on_bar(self, bar: StreamBar) -> None:
        kept = self._bars.get(bar.ticker)
        if kept is None:
            kept = self._bars[bar.ticker] = deque(maxlen=_BARS_KEPT)
        kept.append(bar)
        self._tell(_Item(self._marked(), closed=bar))

    def _on_filled(self, bars: list[StreamBar]) -> None:
        self._tell(_Item(self._marked(), filled=tuple(bars)))

    def _tell(self, item: _Item) -> None:
        for listener in self._listeners:
            listener(item)


class _FeedSource(StreamingSource):
    """Stands for the hosted source: it says what volumes cover, and never
    streams itself."""

    source_id = "app"

    def __init__(self, feed: LiveFeed) -> None:
        self._feed = feed

    @classmethod
    def from_settings(cls, ctx: StreamContext) -> Self:
        raise StreamError("the app's feed is made by the app")

    def stream(self, tickers: Sequence[str]) -> Iterator[StreamEvent]:
        raise StreamError("the app's feed streams through its host")

    def volume_coverage(self, ticker: str) -> VolumeCoverage:
        return self._feed.volume_coverage(ticker)


class _HealthNow:
    """The hosted stream's health now, whichever runner stands behind it."""

    def __init__(self, feed: LiveFeed) -> None:
        self._feed = feed

    def __getattr__(self, name: str) -> Any:
        health = self._feed.health() or StreamHealth("app", state="connecting")
        return getattr(health, name)


class EngineFeed:
    """See the module doc. ``tickers`` are the engine's: other symbols of
    the shared stream never reach it. It listens from the moment it is made,
    so nothing is lost while the engine's lake is copied."""

    def __init__(
        self,
        feed: LiveFeed,
        tickers: Sequence[str],
        *,
        clock: Clock = SYSTEM_CLOCK,
        heartbeat_seconds: float = 5.0,
    ) -> None:
        self._feed = feed
        self.tickers = list(tickers)
        self._wanted = frozenset(tickers)
        self.clock = clock
        self.heartbeat_seconds = heartbeat_seconds
        self.source: StreamingSource = _FeedSource(feed)
        self.health: Any = _HealthNow(feed)
        self.subscribers: list[Callable[[StreamEvent], object]] = []
        self.gap_subscribers: list[Callable[[list[StreamBar]], object]] = []
        self._queue: queue.Queue[_Item | None] = queue.Queue()
        self._marks: frozenset[str] = frozenset()
        #: Events a subscriber failed on.
        self.errors = 0
        self._stop = threading.Event()
        now = clock.now()
        #: The first minute the engine builds itself.
        self.from_minute = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
        self._end = feed.listen(self._put)

    def marked_tickers(self) -> frozenset[str]:
        """The tickers that missed minutes when the event in hand came in."""
        return self._marks & self._wanted

    def stop(self) -> None:
        self._end()
        self._stop.set()
        self._queue.put(None)

    def run(self) -> None:
        """Hand every item to the subscribers until :meth:`stop`. A quiet
        stream gives heartbeats, so the engine's clock and its stop time go
        on."""
        try:
            while not self._stop.is_set():
                try:
                    item = self._queue.get(timeout=self.heartbeat_seconds)
                except queue.Empty:
                    self._send(Heartbeat(self.clock.now(), "app"))
                    continue
                if item is None:
                    continue
                self._marks = item.marks
                bars = list(item.filled) if item.closed is None else [item.closed]
                if bars:
                    for gap_subscriber in list(self.gap_subscribers):
                        self._call(gap_subscriber, bars)
                if item.event is not None:
                    self._send(item.event)
        finally:
            self._end()

    def _put(self, item: _Item) -> None:
        event, closed = item.event, item.closed
        if closed is not None:
            # a later minute the engine builds itself, from its own events
            if closed.ticker not in self._wanted or closed.timestamp >= self.from_minute:
                return
        elif item.filled:
            mine = tuple(b for b in item.filled if b.ticker in self._wanted)
            if not mine:
                return
            item = replace(item, filled=mine)
        elif event is not None and not isinstance(event, Heartbeat):
            data: DataEvent = event
            if data.ticker not in self._wanted or data.timestamp < self.from_minute:
                return
        self._queue.put(item)

    def _send(self, event: StreamEvent) -> None:
        for subscriber in list(self.subscribers):
            self._call(subscriber, event)

    def _call[T](self, subscriber: Callable[[T], object], item: T) -> None:
        try:
            subscriber(item)
        except Exception as exc:  # one event never ends the engine's day
            self.errors += 1
            _log.error("feed.subscriber_failed", error=str(exc), kind=type(item).__name__)
