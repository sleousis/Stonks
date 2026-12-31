"""One stream for the whole app (REQ-LEAD-LIVE-1, REQ-LEAD-INTRA-2): the
latest prices, and the feed an engine inside the app listens to."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta

from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import Heartbeat, QuoteTick, StreamBar, TradeTick
from stonks.streaming.feed import EngineFeed, LiveFeed, LivePriceBoard
from stonks.streaming.health import StreamHealth

M0 = datetime(2026, 9, 28, 14, 0, tzinfo=UTC)
ONE = timedelta(minutes=1)


def trade(ticker: str, seconds: float, price: float) -> TradeTick:
    return TradeTick(ticker, M0 + timedelta(seconds=seconds), price, 5, "fake")


def quote(ticker: str, seconds: float, bid: float, ask: float, **kw) -> QuoteTick:
    return QuoteTick(ticker, M0 + timedelta(seconds=seconds), bid, ask, source="fake", **kw)


def minute(n: int, ticker: str = "A.US", close: float = 10.0) -> StreamBar:
    return StreamBar(
        ticker, M0 + n * ONE, Interval.MIN_1, close, close, close, close, 5, "fake", False, "venue"
    )


class FakeSource:
    def volume_coverage(self, ticker: str) -> str:
        return "venue"

    def venue(self, ticker: str) -> str:
        return "Cboe"


class FakeRunner:
    def __init__(self) -> None:
        self.source = FakeSource()
        self.health = StreamHealth("fake", state="live")
        self.subscribers: list = []
        self.gap_subscribers: list = []
        self.bar_subscribers: list = []
        self.marks: frozenset[str] = frozenset()

    def marked_tickers(self) -> frozenset[str]:
        return self.marks

    def event(self, event) -> None:
        for s in self.subscribers:
            s(event)

    def closed(self, bar) -> None:
        for s in self.bar_subscribers:
            s(bar)

    def filled(self, bars) -> None:
        for s in self.gap_subscribers:
            s(bars)


# ---- the latest prices -------------------------------------------------------------------


def test_the_board_keeps_the_newest_trade():
    board = LivePriceBoard()
    board.on_event(trade("A.US", 10, 11.0))
    board.on_event(trade("A.US", 5, 9.0))  # late
    board.on_event(quote("B.US", 6, 20.0, 20.2, delayed=True))
    board.on_event(Heartbeat(M0))
    now = board.get("A.US")
    assert now is not None and (now.price, now.at) == (11.0, M0 + timedelta(seconds=10))
    assert board.get("B.US") is None
    assert list(board.prices(["A.US", "B.US"])) == ["A.US"]


def test_a_quote_counts_only_for_a_ticker_that_never_traded():
    board = LivePriceBoard()
    board.on_event(quote("A.US", 20, 10.0, 12.0))
    first = board.get("A.US")
    assert first is not None and first.price == 11.0
    board.on_event(trade("A.US", 21, 10.5))
    board.on_event(quote("A.US", 30, 1.0, 2.0))
    last = board.get("A.US")
    assert last is not None and last.price == 10.5


def test_changed_prices_are_handed_out_once():
    board = LivePriceBoard()
    board.on_event(trade("A.US", 1, 11.0))
    assert [p.ticker for p in board.take_changed()] == ["A.US"]
    assert board.take_changed() == []
    board.clear()
    assert board.get("A.US") is None


# ---- the engine's feed --------------------------------------------------------------------


def run_feed(feed: EngineFeed, act) -> tuple[list, list]:
    events: list = []
    bars: list = []
    feed.subscribers.append(lambda e: events.append((e, feed.marked_tickers())))
    feed.gap_subscribers.append(bars.extend)
    thread = threading.Thread(target=feed.run, daemon=True)
    act()
    thread.start()
    while not feed._queue.empty():
        pass
    feed.stop()
    thread.join(10)
    assert not thread.is_alive()
    return events, bars


def test_an_engine_that_starts_inside_a_minute_takes_it_from_the_stream():
    runner, live = FakeRunner(), LiveFeed()
    live.attach(runner)  # type: ignore[arg-type]
    runner.closed(minute(-2))
    runner.closed(minute(-1, "OTHER.US"))
    clock = FakeClock(M0 + timedelta(seconds=30))
    feed = EngineFeed(live, ["A.US"], clock=clock, heartbeat_seconds=0.01)
    assert live.closed_bars(["A.US"]) == [minute(-2)]

    def act() -> None:
        runner.event(trade("A.US", 40, 10.0))  # the minute it started in
        runner.event(trade("OTHER.US", 61, 10.0))
        runner.closed(minute(0))
        runner.event(trade("A.US", 61, 11.0))
        runner.closed(minute(1))  # the engine builds this one itself

    events, bars = run_feed(feed, act)
    trades = [e for e, _ in events if isinstance(e, TradeTick)]
    assert [t.price for t in trades] == [11.0]
    assert bars == [minute(0)]


def test_a_mark_travels_with_the_event_it_was_set_for():
    runner, live = FakeRunner(), LiveFeed()
    live.attach(runner)  # type: ignore[arg-type]
    feed = EngineFeed(live, ["A.US"], clock=FakeClock(M0 - ONE), heartbeat_seconds=0.01)

    def act() -> None:
        runner.marks = frozenset({"A.US", "OTHER.US"})
        runner.event(trade("A.US", 1, 10.0))
        runner.filled([minute(-3), minute(-3, "OTHER.US")])
        runner.marks = frozenset()
        runner.event(trade("A.US", 2, 10.0))

    events, bars = run_feed(feed, act)
    marks = [m for e, m in events if isinstance(e, TradeTick)]
    assert marks == [frozenset({"A.US"}), frozenset()]
    assert bars == [minute(-3)]


def test_a_quiet_stream_gives_heartbeats_and_a_failing_reader_goes_on():
    live = LiveFeed()
    feed = EngineFeed(live, ["A.US"], clock=FakeClock(M0), heartbeat_seconds=0.01)
    seen = threading.Event()
    beats = 0

    def broken(event) -> None:
        nonlocal beats
        beats += 1
        if beats >= 2:
            seen.set()
        raise RuntimeError("boom")

    feed.subscribers.append(broken)
    thread = threading.Thread(target=feed.run, daemon=True)
    thread.start()
    assert seen.wait(10)
    feed.stop()
    thread.join(10)
    assert feed.errors >= 2 and feed.health.state == "connecting"
