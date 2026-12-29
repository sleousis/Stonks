"""A stream thread that pauses (a slow write, a refill, a long decision)
still builds whole minute bars (REQ-ADV-STREAM-7). The feed keeps queueing
meanwhile, so the clock is ahead of the ticks that wait."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.stream import Heartbeat, StreamBar, TradeTick
from stonks.engine.driver import BarClose, EventDriver
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings
from tests.fakes.live_feed import Dropped, LiveFeed, WallClock

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)


def at(seconds: float) -> datetime:
    return M0 + timedelta(seconds=seconds)


def trades(start: int, stop: int, ticker: str = "A.US") -> list[TradeTick]:
    """One trade a second of size 10, the price one cent up each second."""
    return [
        TradeTick(ticker, at(s), round(100 + s / 100, 2), 10, "live-feed")
        for s in range(start, stop)
    ]


def cfg(**kw) -> StreamingSettings:
    return StreamingSettings.model_validate({"tickers": ["A.US", "B.US"], "backfill": False} | kw)


class Pause:
    """A subscriber that holds the stream thread once, at a given event."""

    def __init__(self, clock: WallClock, when: datetime, seconds: float) -> None:
        self.clock, self.when, self.seconds = clock, when, seconds

    def __call__(self, event) -> None:
        if self.seconds and event.timestamp >= self.when:
            self.clock.advance(self.seconds)
            self.seconds = 0


def run(feed: LiveFeed, clock: WallClock, settings: StreamingSettings | None = None, **kw):
    runner = StreamRunner(feed, settings or cfg(), clock=clock, sleep=clock.advance, **kw)
    feed.on_end = runner.stop
    bars: list[StreamBar] = []
    runner.bar_subscribers.append(bars.append)
    runner.run()
    return runner, bars


@pytest.mark.parametrize("seconds", [45, 150])
def test_a_pause_leaves_every_minute_bar_whole(seconds):
    clock = WallClock(at(0))
    feed = LiveFeed(clock, trades(0, 300), until=at(310))
    runner, bars = run(feed, clock, subscribers=[Pause(clock, at(30), seconds)])
    assert [(b.timestamp, b.volume, b.close) for b in bars] == [
        (at(60 * m), 600, round(100 + (60 * m + 59) / 100, 2)) for m in range(5)
    ]
    assert runner.health.late_ticks == 0


def test_a_quiet_ticker_closes_with_the_stream_of_the_others():
    clock = WallClock(at(0))
    feed = LiveFeed(clock, [trades(5, 6, "B.US")[0], *trades(6, 70)])
    _, bars = run(feed, clock)
    # B.US never trades again: a tick of A.US past the grace closes its minute
    assert [(b.ticker, b.timestamp) for b in bars] == [("A.US", M0), ("B.US", M0)]


def test_silence_closes_the_minute_on_the_clock():
    clock = WallClock(at(0))
    closed_at: list[datetime] = []
    feed = LiveFeed(clock, trades(0, 58), until=at(75))
    run(feed, clock, bar_subscribers=[lambda _b: closed_at.append(clock.now())])
    assert closed_at == [at(62)]


def test_a_stop_behind_the_feed_writes_no_cut_off_minute():
    clock = WallClock(at(0))
    feed = LiveFeed(clock, trades(0, 300))
    runner = StreamRunner(feed, cfg(), clock=clock)
    bars: list[StreamBar] = []
    runner.bar_subscribers.append(bars.append)

    def hold_then_stop(event) -> None:
        if event.timestamp == at(90):  # half of the second minute is still in line
            clock.advance(150)
            runner.stop()

    runner.subscribers.append(hold_then_stop)
    runner.run()
    assert [(b.timestamp, b.volume) for b in bars] == [(M0, 600)]


def test_a_stop_while_the_feed_is_quiet_writes_the_minute_that_ended():
    clock = WallClock(at(0))
    feed = LiveFeed(clock, trades(0, 58), until=at(61), heartbeat_seconds=30)
    _, bars = run(feed, clock)
    assert [(b.timestamp, b.volume) for b in bars] == [(M0, 580)]


def test_a_refill_waits_until_the_stream_has_built_its_last_minute():
    """The vendor's bars land last. A refill that starts on a clock ahead of
    the ticks would be overwritten by the minute still being built."""
    clock = WallClock(at(0))
    order: list[tuple[str, datetime]] = []

    class Store:
        def upsert(self, frame):
            order.extend(
                ("stream", ts.to_pydatetime().replace(tzinfo=UTC)) for ts in frame["timestamp"]
            )
            return len(frame)

        def delete(self, ticker, interval, timestamps):  # pragma: no cover - unused
            return 0

    class Refill:
        def backfill(self, tickers, start, end):
            order.append(("refill", end))
            return len(tickers)

    feed = LiveFeed(
        clock,
        [*trades(0, 30), Dropped(at(300)), *trades(300, 600)],
        until=at(605),
    )
    run(
        feed,
        clock,
        cfg(backfill=True, backfill_delay_seconds=120, flush_seconds=1),
        store=Store(),
        backfiller=Refill(),
        subscribers=[Pause(clock, at(310), 150)],
    )
    refill = order.index(("refill", at(300)))
    assert ("stream", at(300)) in order[:refill]
    assert ("stream", at(300)) not in order[refill:]


@pytest.mark.parametrize("seconds", [45, 150])
def test_the_engine_decides_on_whole_bars_after_a_slow_decision(seconds):
    clock = WallClock(at(0))
    driver = EventDriver(LiveFeed(clock, trades(0, 300), until=at(310)), clock=clock)
    seen: list[tuple[datetime, int]] = []

    def slow(event: BarClose) -> None:
        seen.extend((b.timestamp, b.volume) for b in event.bars)
        if event.sequence == 1:
            clock.advance(seconds)

    driver.register(slow)
    driver.run(["A.US"])
    assert seen == [(at(60 * m), 600) for m in range(5)]
    assert driver.stats.late_bars == 0 and driver.builder.late_ticks == 0


def test_the_engine_never_decides_on_a_minute_it_was_stopped_in():
    clock = WallClock(at(0))
    driver = EventDriver(LiveFeed(clock, []), clock=clock)
    seen: list[BarClose] = []
    driver.register(seen.append, name="seen")
    for event in trades(0, 90):
        driver.on_event(event)
    clock.advance(300)  # the rest of the second minute still waits in line
    driver.finish(drain=False)
    assert [e.at for e in seen] == [at(60)]


def test_a_live_heartbeat_dispatches_on_the_clock():
    clock = WallClock(at(0))
    driver = EventDriver(LiveFeed(clock, []), clock=clock)
    driver.on_event(trades(10, 11)[0])
    clock.reach(at(61))
    assert driver.on_event(Heartbeat(clock.now())) == []
    clock.reach(at(66))
    (event,) = driver.on_event(Heartbeat(clock.now()))
    assert event.at == at(60)
