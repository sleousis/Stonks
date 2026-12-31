"""One silent feed of several is noticed while the others go on
(REQ-ADV-STREAM-5)."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from stonks.core.stream import QuoteTick, StreamEvent, TradeTick
from stonks.scheduling.calendar import get_calendar
from stonks.scheduling.metrics import render_prometheus
from stonks.streaming.base import ONE_FEED
from stonks.streaming.health import StreamHealth, stream_metric_families
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings
from stonks.streaming.silence import ticker_hours
from stonks.streaming.sources.eodhd_ws import EodhdStreamSource
from tests.fakes.live_feed import LiveFeed, WallClock

OPEN = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
US, COIN = "A.US", "BTC-USD.CC"


def ticks(ticker: str, start: datetime, seconds: int, step: int = 1) -> list[TradeTick]:
    return [
        TradeTick(ticker, start + timedelta(seconds=s), 10.0, 1, "live-feed")
        for s in range(0, seconds, step)
    ]


def merged(*parts: Sequence[StreamEvent]) -> list[StreamEvent]:
    return sorted((e for part in parts for e in part), key=lambda e: e.timestamp)


class TwoFeeds(LiveFeed):
    """US shares on one connection and crypto on another."""

    def by_feed(self, tickers):
        out: dict[str, list[str]] = {}
        for t in tickers:
            out.setdefault("crypto" if t.endswith(".CC") else "us", []).append(t)
        return out

    def feed_of(self, event):
        return "crypto" if event.ticker.endswith(".CC") else "us"


class Rest:
    def __init__(self) -> None:
        self.calls: list[tuple[list[str], datetime, datetime]] = []

    def backfill(self, tickers, start, end):
        self.calls.append((list(tickers), start, end))
        return len(tickers)


def run(events, *, start: datetime, until: datetime, rest: Rest | None = None, **kw):
    clock = WallClock(start)
    feed = TwoFeeds(clock, events, until=until)
    cfg = StreamingSettings.model_validate(
        {"tickers": [US, COIN], "backfill": rest is not None, "backfill_delay_seconds": 0}
    )
    runner = StreamRunner(
        feed,
        cfg,
        hours=get_calendar("XNYS"),
        hours_of=ticker_hours(get_calendar("XNYS")),
        backfiller=rest,
        clock=clock,
        sleep=clock.advance,
        **kw,
    )
    feed.on_end = runner.stop
    states: list[list[str]] = []
    runner.subscribers.append(lambda _e: states.append(list(runner.health.silent_feeds)))
    return runner.run(), states


def test_a_silent_feed_is_noticed_while_another_one_goes_on():
    start = OPEN + timedelta(hours=1)
    quiet_from, back = start + timedelta(minutes=5), start + timedelta(minutes=64)
    rest = Rest()
    health, states = run(
        merged(ticks(US, start, 300), ticks(COIN, start, 70 * 60), ticks(US, back, 360)),
        start=start,
        until=start + timedelta(minutes=70),
        rest=rest,
    )
    assert health.disconnects >= 1 and health.last_problem == "stale"
    assert ["us"] in states  # the status names it
    assert health.silent_feeds == []  # until it sends prices again
    (gap,) = [g for g in health.gaps if g.reason != "startup"]
    assert (gap.reason, gap.tickers) == ("stale", (US,))
    assert gap.start == quiet_from - timedelta(seconds=1) and gap.end == back
    # only its own tickers are refilled
    assert rest.calls[1:] == [([US], gap.start, back)]


def test_a_feed_that_stays_silent_does_not_keep_interrupting_the_others():
    start = OPEN + timedelta(hours=1)
    health, states = run(
        merged(ticks(US, start, 300), ticks(COIN, start, 65 * 60)),
        start=start,
        until=start + timedelta(minutes=65),
    )
    assert 2 <= health.disconnects <= 14  # 1, 2, 4 and then every 5 minutes, not every minute
    assert health.silent_feeds == ["us"]
    assert states[-1] == ["us"]


def test_a_feed_that_trades_rarely_seldom_interrupts_the_others():
    start = OPEN + timedelta(hours=1)
    health, _ = run(
        merged(ticks(US, start, 3000, step=90), ticks(COIN, start, 3000)),
        start=start,
        until=start + timedelta(seconds=3000),
    )
    assert health.disconnects == 1  # it then gets a longer wait, not one cut per trade


def test_each_feed_is_judged_by_its_own_market():
    night = datetime(2026, 9, 29, 2, 0, tzinfo=UTC)  # New York is closed, crypto never is
    health, _ = run(merged(ticks(COIN, night, 60)), start=night, until=night + timedelta(minutes=3))
    assert health.disconnects == 1
    assert health.silent_feeds == ["crypto"]


def test_a_closed_market_may_be_silent():
    evening = datetime(2026, 9, 28, 19, 59, tzinfo=UTC)
    health, _ = run(
        merged(ticks(US, evening, 60), ticks(COIN, evening, 3600)),
        start=evening,
        until=evening + timedelta(hours=1),
    )
    assert health.disconnects == 0 and health.silent_feeds == []


def test_the_night_does_not_count_against_the_first_minute_of_the_session():
    before = OPEN - timedelta(minutes=10)
    health, _ = run(
        merged(
            ticks(US, before, 5),
            ticks(COIN, before, 660),
            ticks(US, OPEN + timedelta(seconds=40), 20),
        ),
        start=before,
        until=OPEN + timedelta(minutes=1),
    )
    assert health.disconnects == 0


def test_a_busy_reader_is_not_a_silent_feed():
    start = OPEN + timedelta(hours=1)
    clock = WallClock(start)
    feed = TwoFeeds(
        clock,
        merged(ticks(US, start, 600), ticks(COIN, start + timedelta(seconds=0.5), 600)),
        until=start + timedelta(minutes=10),
    )
    runner = StreamRunner(
        feed,
        StreamingSettings.model_validate({"tickers": [US, COIN], "backfill": False}),
        hours=get_calendar("XNYS"),
        clock=clock,
        sleep=clock.advance,
    )
    feed.on_end = runner.stop
    held = {"seconds": 90}

    def slow(event) -> None:
        if held["seconds"] and event.timestamp >= start + timedelta(seconds=60):
            clock.advance(held["seconds"])
            held["seconds"] = 0

    runner.subscribers.append(slow)
    assert runner.run().disconnects == 0


def test_the_vendor_source_names_its_feeds():
    src = EodhdStreamSource("key", quotes=True)
    assert src.by_feed(["AAPL.US", COIN, "EURUSD.FOREX", "VOD.LSE"]) == {
        "us": ["AAPL.US"],
        "us-quote": ["AAPL.US"],
        "crypto": [COIN],
        "forex": ["EURUSD.FOREX"],
        "eu": ["VOD.LSE"],
        "eu-quote": ["VOD.LSE"],
    }
    trade = TradeTick("AAPL.US", OPEN, 10.0, 1)
    quote = QuoteTick("AAPL.US", OPEN, 9.9, 10.1)
    assert (src.feed_of(trade), src.feed_of(quote)) == ("us", "us-quote")
    assert src.feed_of(QuoteTick("EURUSD.FOREX", OPEN, 1.1, 1.2)) == "forex"


def test_a_source_with_one_connection_is_one_feed():
    clock = WallClock(OPEN)
    feed = LiveFeed(clock, [])
    assert feed.by_feed([US, COIN]) == {ONE_FEED: [US, COIN]}
    assert feed.feed_of(TradeTick(US, OPEN, 10.0, 1)) == ONE_FEED


def test_silent_feeds_show_in_the_status_and_the_metrics():
    health = StreamHealth(source="eodhd", silent_feeds=["us"])
    assert StreamHealth.from_snapshot(health.snapshot()).silent_feeds == ["us"]
    text = render_prometheus(stream_metric_families(health))
    assert 'stonks_stream_silent_feeds{source="eodhd"} 1' in text
