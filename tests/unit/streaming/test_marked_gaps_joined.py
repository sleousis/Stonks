"""Marks of tickers with missing minutes (REQ-LEAD-LIVE-10) together with
feeds that fail on their own (REQ-ADV-STREAM-5), lake work beside the ticks
and refills asked again (REQ-ADV-STREAM-6)."""

from __future__ import annotations

import threading
from datetime import timedelta

import pytest

from stonks.scheduling.calendar import get_calendar
from stonks.streaming.base import BackfillError
from stonks.streaming.gaps import RecentFetcher
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings
from stonks.streaming.silence import ticker_hours
from tests.fakes.live_feed import WallClock
from tests.unit.streaming.test_gaps import DROP, beats, minute, run
from tests.unit.streaming.test_runner import trade
from tests.unit.streaming.test_silent_feed import COIN, OPEN, US, TwoFeeds, merged, ticks

DAY = 24 * 3600


class SlowSink:
    """The app's write lane: it can block, so it runs beside the ticks."""

    waits = True

    def __init__(self) -> None:
        self.free = threading.Event()
        self.writing = 0
        self.most = 0
        self.minutes: list[object] = []

    def upsert(self, frame) -> int:
        self.writing += 1
        self.most = max(self.most, self.writing)
        assert self.free.wait(10)
        self.minutes += list(frame["timestamp"])
        self.writing -= 1
        return len(frame)

    def delete(self, ticker, interval, timestamps) -> int:  # pragma: no cover - unused
        return 0


def test_a_ticker_stays_marked_until_the_filled_minutes_are_stored():
    sink = SlowSink()
    r, src = run(
        [[trade(1), DROP], [trade(301), *beats(340, 341, 420, 421)]],
        [[minute(n) for n in range(-1, 7)]],
    )
    from stonks.streaming.writer import BarWriter

    r.writer = BarWriter(sink)
    r._beside = True
    heard: list[int] = []
    r.gap_subscribers.append(lambda bars: heard.append(len(bars)))
    seen: list[tuple[set[str], int]] = []

    def watch(event) -> None:
        seen.append((set(r.marked_tickers()), len(heard)))
        if event.timestamp >= trade(421).timestamp:
            sink.free.set()

    r.subscribers.append(watch)
    r.run()
    asked = [m for m, _n in seen]
    assert src.asked and {"A.US"} in asked
    # the answer is in long before the lane lets the write through
    assert all(marked == {"A.US"} for marked, n in seen[2:] if n == 0)
    assert sink.most == 1  # one write at a time
    assert heard and r.marked_tickers() == frozenset()


def test_a_silent_feed_marks_its_own_tickers_while_the_others_go_on():
    start = OPEN + timedelta(hours=1)
    back = start + timedelta(minutes=20)
    clock = WallClock(start)
    feed = TwoFeeds(
        clock,
        merged(ticks(US, start, 300), ticks(COIN, start, 25 * 60), ticks(US, back, 300)),
        until=start + timedelta(minutes=25),
    )
    hours = get_calendar("XNYS")
    runner = StreamRunner(
        feed,
        StreamingSettings.model_validate({"tickers": [US, COIN], "backfill": False}),
        hours=hours,
        hours_of=ticker_hours(hours),
        clock=clock,
        sleep=clock.advance,
    )
    feed.on_end = runner.stop
    runner.gaps.clear([US, COIN])
    marked: list[tuple[object, frozenset[str]]] = []
    runner.subscribers.append(lambda e: marked.append((e.timestamp, runner.marked_tickers())))
    runner.run()
    quiet = [m for at, m in marked if start + timedelta(minutes=10) < at < back]
    assert quiet and all(US in m for m in quiet)
    gap = next(g for g in runner.health.gaps if g.tickers == (US,))
    assert gap.end == back


def test_a_mark_ends_with_its_day():
    """Only the vendor's final bars can fill it, and they come after the
    close: the next session starts free."""
    r, _src = run([[trade(3601), *beats(3602, DAY + 60)]], [[minute(50)]], start=3600.0)
    seen: list[frozenset[str]] = []
    r.subscribers.append(lambda _e: seen.append(r.marked_tickers()))
    r.run()
    assert {"A.US"} in seen
    assert r.gaps.get("A.US") is None


class Rest:
    def __init__(self, error: Exception | None = None) -> None:
        self.calls = 0
        self.error = error

    def backfill(self, tickers, start, end) -> int:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return len(tickers)

    def covered(self, tickers, last) -> set[str]:
        return set()


@pytest.mark.parametrize(
    ("error", "calls"),
    [(None, 3), (BackfillError("no bars", empty=("A.US",)), 1)],
)
def test_only_an_answer_that_stops_short_is_asked_for_again(error, calls):
    """Minutes the vendor has not finished yet are asked for later. One it
    has no bars for is not, and both stay marked."""
    rest = Rest(error)
    r, _src = run(
        [[trade(1), DROP], [trade(301), *beats(302, 1300, 1400, 3200, 3300)]],
        [],
        serves=(),
        backfiller=rest,
    )
    r.run()
    assert rest.calls == calls
    assert r.marked_tickers() == {"A.US"}


def test_a_gap_of_both_kinds_is_filled_and_counted_apart():
    r, _src = run(
        [
            [trade(1), trade(2, ticker="B.CC"), DROP],
            [trade(301), trade(302, ticker="B.CC"), *beats(420)],
        ],
        [[minute(n) for n in range(-1, 7)]],
        tickers=("A.US", "B.CC"),
        serves=("A.US",),
        backfiller=Rest(BackfillError("down", failed=("B.CC",))),
    )
    r.run()
    kept = {g.tickers: g.backfilled for g in r.health.gaps if g.reason == "disconnect"}
    assert kept == {("A.US",): True, ("B.CC",): False}
    assert (r.health.backfills_ok, r.health.gaps_open) == (1, 1)
    assert r.marked_tickers() == {"B.CC"}


def test_new_symbols_are_judged_by_their_own_feed():
    start = OPEN + timedelta(hours=1)
    clock = WallClock(start)
    feed = TwoFeeds(clock, ticks(US, start, 60), until=start + timedelta(minutes=1))
    runner = StreamRunner(
        feed,
        StreamingSettings.model_validate({"tickers": [US], "backfill": False}),
        clock=clock,
        sleep=clock.advance,
        fetcher=RecentFetcher(lambda _t: [], workers=0),
    )
    feed.on_end = runner.stop
    runner.set_tickers([US, COIN])
    runner.run()
    assert runner._watch.tickers("crypto") == (COIN,)
