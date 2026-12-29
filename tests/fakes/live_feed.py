"""A live price feed for stream tests: it queues while its reader is busy.

A vendor's websocket has a thread that keeps receiving while the stream
thread writes, refills or decides. :class:`LiveFeed` behaves like that on a
:class:`WallClock`: an event is handed out once its time has come, events
that came during a pause wait in line and come out at once after it, and a
heartbeat comes only when nothing waits.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Callable, Iterator, Sequence
from datetime import datetime, timedelta

from stonks.core.stream import Heartbeat, StreamEvent
from stonks.streaming.base import StreamContext, StreamDisconnectedError, StreamingSource


class WallClock:
    """A clock the test moves. Not a ``FakeClock``, so an event driver on it
    runs live and never moves it."""

    def __init__(self, start: datetime) -> None:
        self._now = start

    def now(self) -> datetime:
        return self._now

    def advance(self, seconds: float) -> None:
        self._now += timedelta(seconds=seconds)

    def reach(self, when: datetime) -> None:
        self._now = max(self._now, when)


class Dropped(StreamDisconnectedError):
    """The connection is lost and works again at ``back``."""

    def __init__(self, back: datetime) -> None:
        super().__init__("dropped")
        self.back = back


class LiveFeed(StreamingSource):
    source_id = "live-feed"

    def __init__(
        self,
        clock: WallClock,
        events: Sequence[StreamEvent | Dropped],
        *,
        until: datetime | None = None,
        heartbeat_seconds: float = 5.0,
        on_end: Callable[[], object] | None = None,
    ) -> None:
        """``events`` in time order, :class:`Dropped` for a lost connection.
        What comes while nobody is connected is lost. After the last event the
        feed is silent up to ``until`` and then calls ``on_end`` (a runner's
        ``stop``)."""
        self.clock = clock
        self.waiting = deque(events)
        self.until = until
        self.heartbeat = timedelta(seconds=heartbeat_seconds)
        self.on_end = on_end
        self.opened = 0
        self.back = clock.now()
        self.closed = False

    @classmethod
    def from_settings(cls, ctx: StreamContext):  # pragma: no cover - not built from settings
        raise NotImplementedError

    def _quiet_until(self, when: datetime) -> Iterator[Heartbeat]:
        while self.clock.now() < when:
            beat = self.clock.now() + self.heartbeat
            self.clock.reach(min(beat, when))
            if beat <= when:
                yield Heartbeat(self.clock.now())

    def stream(self, tickers: Sequence[str]) -> Iterator[StreamEvent]:
        self.closed = False
        self.opened += 1
        self.clock.reach(self.back)
        began = self.clock.now()
        while self.waiting:
            item = self.waiting[0]
            if isinstance(item, Dropped):
                self.waiting.popleft()
                self.back = item.back
                raise item
            if item.timestamp < began:
                self.waiting.popleft()  # it came while nobody was connected
                continue
            yield from self._quiet_until(item.timestamp)
            if self.closed:
                return
            self.waiting.popleft()
            yield item
        if self.until is not None:
            yield from self._quiet_until(self.until)
        if self.on_end is not None:
            self.on_end()

    def close(self) -> None:
        self.closed = True
