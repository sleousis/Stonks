"""Minutes missing in the running session: marked per ticker, filled the
same day from the source's newest minutes, and nothing opened until then
(REQ-LEAD-LIVE-10)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import Heartbeat, StreamBar
from stonks.core.types import Order
from stonks.streaming.base import StreamDisconnectedError
from stonks.streaming.gaps import (
    GapBook,
    RecentFetcher,
    StateGapStore,
    TickerGap,
    newest_minutes,
    split_gap_orders,
)
from stonks.streaming.health import StreamHealth
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamingSettings
from tests.unit.streaming.test_runner import FakeHours, FakeSource, at, stored, trade

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
ONE = timedelta(minutes=1)
NOW = M0 + 60 * ONE


def minute(n: int, ticker: str = "A.US", close: float = 50.0) -> StreamBar:
    return StreamBar(
        ticker, M0 + n * ONE, Interval.MIN_1, close, close, close, close, 7, "x", False, "venue"
    )


def book(**kw) -> GapBook:
    b = GapBook(**kw)
    b.mark("A.US", M0 + 10 * ONE, M0 + 20 * ONE, "disconnect", now=NOW)
    return b


# ---- the book ----------------------------------------------------------------------------


def test_an_answer_that_spans_the_gap_closes_it():
    b = book()
    out = b.settle("A.US", [minute(n) for n in range(5, 25)], NOW)
    assert out.closed and not b
    assert [x.timestamp for x in out.bars] == [M0 + n * ONE for n in range(10, 21)]


def test_a_quiet_minute_inside_the_answer_is_no_hole():
    b = book()
    assert b.settle("A.US", [minute(9), minute(15), minute(22)], NOW).closed


def test_the_vendor_lagging_behind_keeps_the_mark_for_the_rest():
    b = book()
    out = b.settle("A.US", [minute(n) for n in range(5, 16)], NOW)
    gap = b.get("A.US")
    assert not out.closed and gap is not None
    assert (gap.first, gap.last) == (M0 + 16 * ONE, M0 + 20 * ONE)
    assert gap.next_try == NOW + timedelta(seconds=30)
    assert b.settle("A.US", [minute(n) for n in range(12, 21)], NOW).closed


def test_a_start_out_of_reach_waits_for_the_final_bars():
    b = book()
    out = b.settle("A.US", [minute(n) for n in range(15, 25)], NOW)
    gap = b.get("A.US")
    assert not out.closed and len(out.bars) == 6 and gap is not None
    assert (gap.first, gap.last, gap.next_try) == (M0 + 10 * ONE, M0 + 14 * ONE, None)
    assert b.due(NOW + timedelta(hours=5)) == []
    assert b.tickers == {"A.US"}


def test_no_answer_is_asked_for_again_later_and_later():
    b = book(retry=timedelta(seconds=30), retry_max=timedelta(minutes=2))
    waits = []
    for _ in range(4):
        b.settle("A.US", [], NOW)
        gap = b.get("A.US")
        assert gap is not None and gap.next_try is not None
        waits.append((gap.next_try - NOW).total_seconds())
    assert waits == [60, 120, 120, 120]


def test_a_second_gap_joins_the_first():
    b = book()
    b.mark("A.US", M0 + 30 * ONE, M0 + 31 * ONE, "stale", now=NOW)
    gap = b.get("A.US")
    assert gap is not None and (gap.first, gap.last) == (M0 + 10 * ONE, M0 + 31 * ONE)


def test_the_marks_outlive_a_restart(state):
    @contextmanager
    def opened():
        yield state

    store = StateGapStore(opened)
    b = book(store=store)
    b.mark("B.US", M0, M0 + ONE, "stale", now=NOW)
    b.clear(["B.US"])
    again = GapBook(store=store)
    again.restore(store.load(M0.date()), NOW)
    gap = again.get("A.US")
    assert gap is not None and (gap.first, gap.last) == (M0 + 10 * ONE, M0 + 20 * ONE)
    assert again.tickers == {"A.US"} and again.due(NOW) == [gap]
    # yesterday's marks are the final bars' business
    assert store.load(date(2026, 9, 29)) == []


def test_a_store_that_fails_never_loses_the_mark():
    class Broken:
        def load(self, day):
            raise RuntimeError

        def save(self, gap):
            raise RuntimeError("disk full")

        def remove(self, tickers):
            raise RuntimeError

    assert book(store=Broken()).tickers == {"A.US"}


def test_opening_orders_on_a_marked_ticker_wait_and_closes_go():
    def order(i, ticker, side):
        return Order(client_id=i, ticker=ticker, side=side, quantity=1.0)

    orders = [order("1", "A.US", "buy"), order("2", "B.US", "buy"), order("3", "A.US", "sell")]
    kept, held = split_gap_orders(orders, {"A.US"}, {"A.US": 5.0})
    assert [o.client_id for o in kept] == ["2", "3"] and [o.client_id for o in held] == ["1"]
    # a short sale opens too
    kept, held = split_gap_orders(orders[2:], {"A.US"}, {})
    assert kept == [] and len(held) == 1
    assert split_gap_orders(orders, frozenset(), {})[1] == []


# ---- through the runner -------------------------------------------------------------------


class RecentSource(FakeSource):
    """A source that serves its newest minutes, as EODHD's does."""

    def __init__(self, *args, answers, serves=("A.US",), **kw):
        super().__init__(*args, **kw)
        self.answers = answers
        self.serves = serves
        self.asked: list[tuple[str, datetime]] = []
        self.marked: list[tuple[float, set[str]]] = []

    def serves_recent(self, ticker):
        return ticker in self.serves

    def recent_minutes(self, ticker):
        self.asked.append((ticker, self.clock.now()))
        got = self.answers.pop(0) if self.answers else []
        if isinstance(got, Exception):
            raise got
        return got

    def stream(self, tickers):
        for ev in super().stream(tickers):
            yield ev
            assert self.runner is not None
            seconds = (ev.timestamp - M0).total_seconds()
            self.marked.append((seconds, set(self.runner.marked_tickers())))


def run(sessions, answers, *, lake=None, tickers=("A.US",), start=-1.0, **kw):
    clock = FakeClock(at(start))
    src = RecentSource(sessions, clock, answers=answers, serves=kw.pop("serves", tickers))
    cfg = StreamingSettings.model_validate(
        {
            "tickers": list(tickers),
            "bar_grace_seconds": 0,
            "flush_seconds": 1,
            "stale_after_seconds": 3600,
            "min_gap_seconds": 60,
            "backfill_delay_seconds": 0,
            "backoff": {"initial_seconds": 1, "jitter": 0},
        }
    )
    r = StreamRunner(
        src,
        cfg,
        store=lake.bar_store if lake is not None else None,
        clock=clock,
        sleep=lambda _s: None,
        hours=FakeHours(),
        fetcher=RecentFetcher(src.recent_minutes, workers=0),
        **kw,
    )
    src.runner = r
    return r, src


def beats(*seconds):
    return [Heartbeat(at(s)) for s in seconds]


DROP = StreamDisconnectedError("dropped")


def test_a_dropped_connection_is_filled_the_same_day_from_the_source(lake):
    answer = [minute(n) for n in range(-5, 6)]
    r, src = run(
        [
            [trade(1), trade(61, 11.0), DROP],
            [trade(301, 12.0), *beats(310, 330, 365, 370, 380)],
        ],
        [[minute(n) for n in range(-5, 4)], answer],
        lake=lake,
    )
    heard: list[list[StreamBar]] = []
    r.gap_subscribers.append(heard.append)
    health = r.run()
    # connected at 301 s, asked 30 s later and again until minute 5 is in
    assert [round((t - M0).total_seconds()) for _, t in src.asked] == [365, 380] or [
        round((t - M0).total_seconds()) for _, t in src.asked
    ] == [365]
    frame = stored(lake)
    closes = dict(zip(frame["timestamp"], frame["close"], strict=True))
    first = M0.replace(tzinfo=None)
    assert closes[first] == 10.0  # before the gap: untouched
    assert closes[first + 3 * ONE] == 50.0
    assert heard and all(b.source == "x" for bars in heard for b in bars)
    assert health.gaps[-1].reason == "disconnect"


def test_the_ticker_is_marked_from_the_drop_until_the_minutes_are_in(lake):
    r, src = run(
        [
            [trade(1), trade(61), DROP],
            [trade(301), *beats(320, 335, 400, 420)],
        ],
        [[minute(n) for n in range(-5, 6)]],
        lake=lake,
    )
    health = r.run()
    marks = dict(src.marked)
    assert marks[301] == {"A.US"} and marks[320] == {"A.US"}
    assert marks[420] == set() and r.marked_tickers() == frozenset()
    assert health.backfills_ok == 1 and health.gaps[-1].backfilled is True
    assert health.marked == []


def test_while_the_stream_is_down_every_ticker_is_marked(lake):
    seen = []
    r, _src = run([[trade(1), trade(61), DROP], [trade(120)]], [], lake=lake)
    r._sleep = lambda _s: seen.append(r.marked_tickers())  # the backoff
    r.run()
    assert seen == [frozenset({"A.US"})]


def test_a_failed_answer_keeps_the_mark_and_is_reported(lake):
    r, src = run(
        [[trade(1), DROP], [trade(301), *beats(335, 340, 400)]],
        [RuntimeError("vendor down")],
        lake=lake,
    )
    health = r.run()
    assert len(src.asked) >= 1 and r.marked_tickers() == {"A.US"}
    assert health.last_problem == "backfill" and health.marked[0]["ticker"] == "A.US"


def test_a_late_start_is_filled_from_the_last_stored_minute(lake):
    r, src = run(
        [[trade(601), *beats(635, 700)]],
        [[minute(n) for n in range(4, 11)]],
        lake=lake,
        start=600,
        last_stored=lambda tickers, since: {"A.US": M0 + 5 * ONE},
    )
    r.run()
    assert len(src.asked) == 1 and r.marked_tickers() == frozenset()


def test_a_start_the_source_cannot_reach_stays_marked(lake):
    r, _src = run(
        [[trade(601), *beats(635, 700)]],
        [[minute(n) for n in range(4, 11)]],
        lake=lake,
        start=600,
    )
    health = r.run()
    assert r.marked_tickers() == {"A.US"}
    assert health.gaps[-1].backfilled is False and health.backfills_failed == 1


def test_a_drop_outside_the_session_marks_nothing(lake):
    r, _src = run([[trade(-900), DROP], [trade(-600)]], [], lake=lake, start=-1000)
    r.run()
    assert r.marked_tickers() == frozenset()


class RestFiller:
    def __init__(self, covered):
        self.calls = []
        self._covered = covered

    def backfill(self, tickers, start, end):
        self.calls.append(list(tickers))
        return len(tickers)

    def covered(self, tickers, last):
        return {t for t in tickers if self._covered(t, last)}


@pytest.mark.parametrize("final", [True, False])
def test_a_ticker_without_recent_minutes_waits_until_the_rest_bars_really_came(lake, final):
    rest = RestFiller(lambda t, last: final)
    r, src = run(
        [[trade(1, ticker="B.CC"), DROP], [trade(301, ticker="B.CC"), *beats(310)]],
        [],
        lake=lake,
        tickers=("A.US", "B.CC"),
        serves=("A.US",),
        backfiller=rest,
    )
    r.run()
    assert rest.calls == [["B.CC"]]  # the source fills A.US itself
    assert ("B.CC" in r.marked_tickers()) is not final


def test_health_carries_the_marks_to_another_process():
    h = StreamHealth("x", marked=[TickerGap("A.US", M0, M0, "stale").as_dict()])
    again = StreamHealth.from_snapshot(h.snapshot())
    assert again.marked == h.marked


def test_the_newest_stored_minute_per_ticker(lake):
    from stonks.streaming.writer import BarWriter

    w = BarWriter(lake.bar_store)
    w.add([minute(0), minute(3), minute(1, "B.US")])
    w.flush()
    assert newest_minutes(lake, ["A.US", "B.US", "C.US"], M0 + ONE) == {
        "A.US": M0 + 3 * ONE,
        "B.US": M0 + ONE,
    }
    assert newest_minutes(lake, [], M0) == {}


# ---- symbols in place (REQ-LEAD-LIVE-2) ----------------------------------------------------


class Switching(RecentSource):
    in_place = True

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self.resubscribed: list[list[str]] = []

    def resubscribe(self, tickers):
        self.resubscribed.append(list(tickers))
        return self.in_place


def switching(sessions, in_place, lake):
    r, src = run(sessions, [], lake=lake, tickers=("A.US",), serves=("A.US", "C.US"))
    new = Switching(sessions, src.clock, answers=[], serves=("A.US", "C.US"))
    new.in_place = in_place
    new.runner = r
    r.source = new
    return r, new


def test_new_symbols_apply_on_the_open_connection(lake):
    r, src = switching([[trade(1), *beats(2, 5, 10)]], True, lake)
    r.subscribers.append(lambda ev: r.set_tickers(["A.US", "C.US"]) if ev == at(2) else None)
    r.set_tickers(["A.US", "C.US"])
    health = r.run()
    assert src.resubscribed == [["A.US", "C.US"]] and src.opened == 1
    assert health.tickers == ["A.US", "C.US"] and health.disconnects == 0
    # the added ticker misses the minutes since the open
    assert r.marked_tickers() == {"C.US"}


def test_a_source_that_cannot_change_symbols_connects_again_at_once(lake):
    r, src = switching([[trade(1), *beats(2)], [trade(3)]], False, lake)
    r.set_tickers(["C.US"])
    health = r.run()
    assert src.opened == 2 and health.disconnects == 0 and health.tickers == ["C.US"]


def test_a_ticker_added_over_a_new_connection_misses_the_session_so_far(lake):
    """The new connection is one short gap. The ticker it adds has no minute
    of the session yet, so all of them are missing."""
    sessions = [[trade(601), *beats(602)], [trade(605), *beats(606)]]
    r, src = switching(sessions, False, lake)
    r.clock.set(at(600))
    r._last_stored = lambda tickers, since: {"A.US": M0 + 9 * ONE}
    r.set_tickers(["A.US", "C.US"])
    r.run()
    assert src.opened == 2
    added, kept = r.gaps.get("C.US"), r.gaps.get("A.US")
    assert added is not None and (added.first, added.last) == (M0, M0 + 10 * ONE)
    assert kept is not None and kept.first == M0 + 9 * ONE


def test_a_ticker_that_left_holds_no_gap_open(lake):
    r, _src = switching([[trade(601), *beats(602, 603)]], True, lake)
    r.clock.set(at(600))
    r.set_tickers(["C.US"])
    health = r.run()
    assert r.marked_tickers() == {"C.US"}
    assert [g.backfilled for g in health.gaps] == [True, None]  # A.US is gone, C.US waits


def test_the_same_symbols_change_nothing(lake):
    r, src = switching([[trade(1), *beats(2)]], True, lake)
    r.set_tickers(["A.US"])
    r.run()
    assert src.resubscribed == []
