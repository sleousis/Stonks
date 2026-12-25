"""A store that cannot take bars for a while (a busy write lane) is asked
again after a growing wait, and never holds up the ticks
(docs/design/intraday.md, section 14)."""

from __future__ import annotations

import contextlib
import threading
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar, StreamEvent, TradeTick
from stonks.streaming.backoff import Backoff
from stonks.streaming.lane import LaneBackfiller, LaneBarSink
from stonks.streaming.runner import StreamRunner
from stonks.streaming.settings import StreamBackoffSettings, StreamingSettings
from stonks.streaming.writer import BarWriter
from tests.unit.streaming.test_runner import FakeSource

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


def at(seconds: float) -> datetime:
    return M0 + timedelta(seconds=seconds)


def bar(minute: int) -> StreamBar:
    return StreamBar("A.US", at(60 * minute), Interval.MIN_1, 10, 11, 9, 10, 5)


class BusyStore:
    """Refuses every write while it is busy."""

    def __init__(self) -> None:
        self.busy = True
        self.tried = 0
        self.rows = 0

    def upsert(self, frame: pd.DataFrame) -> int:
        self.tried += 1
        if self.busy:
            raise OSError("busy")
        self.rows += len(frame)
        return len(frame)

    def delete(self, ticker, interval, timestamps) -> int:  # pragma: no cover - unused
        return 0


def _looks(writer: BarWriter, start: float, stop: float) -> list[float]:
    """20 ticks a second: when each failed write was tried."""
    failed: list[float] = []
    for i in range(int(start * 20), int(stop * 20)):
        try:
            writer.maybe_flush(at(i / 20))
        except OSError:
            failed.append(i / 20)
    return failed


def test_a_failed_write_is_tried_again_after_a_growing_wait():
    store = BusyStore()
    writer = BarWriter(store, flush_every=timedelta(seconds=5))
    writer.add([bar(0)])
    failed = _looks(writer, 0, 300)
    waits = [round(b - a) for a, b in zip(failed, failed[1:], strict=False)]
    assert waits == [5, 10, 20, 40, 60, 60, 60]
    assert store.tried == len(failed) == 8
    assert writer.pending == 1  # nothing is lost


def test_a_full_buffer_waits_its_turn_too():
    store = BusyStore()
    writer = BarWriter(store, flush_bars=2, flush_every=timedelta(hours=1))
    writer.add([bar(0), bar(1), bar(2)])
    assert len(_looks(writer, 0, 60)) == 4  # at 0, 5, 15 and 35 s


def test_the_wait_starts_over_once_a_write_worked():
    store = BusyStore()
    writer = BarWriter(store, flush_every=timedelta(seconds=5))
    writer.add([bar(0)])
    _looks(writer, 0, 100)
    store.busy = False
    assert _looks(writer, 100, 170) == [] and store.rows == 1
    store.busy = True
    writer.add([bar(1)])
    failed = _looks(writer, 170, 200)
    assert round(failed[1] - failed[0]) == 5


def test_the_wait_stays_at_its_longest_however_many_tries_fail():
    wait = Backoff(StreamBackoffSettings(initial_seconds=5, max_seconds=60, jitter=0))
    waits = [wait.next_delay() for _ in range(5000)]  # days of failures
    assert waits[:5] == [5, 10, 20, 40, 60] and set(waits[4:]) == {60}
    wait.reset()
    assert wait.next_delay() == 5


def test_a_batch_the_checks_cannot_read_waits_like_a_failed_write():
    class Broken:
        calls = 0

        def split(self, frame, interval):
            self.calls += 1
            raise ValueError("bad frame")

    gate = Broken()
    writer = BarWriter(BusyStore(), flush_every=timedelta(seconds=5), quality=gate)  # type: ignore[arg-type]
    writer.add([bar(0)])
    for i in range(20 * 60):
        with contextlib.suppress(ValueError):
            writer.maybe_flush(at(i / 20))
    assert gate.calls == 4


def test_a_bar_that_closes_during_a_write_is_kept_for_the_next_one():
    writer: BarWriter

    class AddsMeanwhile(BusyStore):
        def upsert(self, frame):
            if not self.tried:
                writer.add([bar(1), StreamBar("A.US", M0, Interval.MIN_1, 10, 12, 9, 12, 6)])
            self.busy = False
            return super().upsert(frame)

    store = AddsMeanwhile()
    writer = BarWriter(store)
    writer.add([bar(0)])
    assert writer.flush() == 1
    assert writer.pending == 2  # the new minute, and the newer bar of the first one
    assert writer.flush() == 2


# ---- the write lane never holds up the stream -----------------------------------------


class HeldLane:
    """The app's write lane while a long job holds it: a write waits for its
    turn and gives up after ``patience`` seconds."""

    def __init__(self, patience: float = 2.0) -> None:
        self.free = threading.Event()
        self.patience = patience
        self.gave_up = 0
        self.ran = 0

    def run(self, fn):
        if not self.free.wait(self.patience):
            self.gave_up += 1
            raise TimeoutError("the lane is busy with a running job")
        self.ran += 1
        return fn()


class _Lake:
    def __init__(self) -> None:
        self.bar_store = BusyStore()
        self.bar_store.busy = False

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        return None


def _settings(**kw) -> StreamingSettings:
    base = {"tickers": ["A.US"], "bar_grace_seconds": 0, "flush_seconds": 1, "backfill": False}
    return StreamingSettings.model_validate(base | kw)


def _trades(*seconds: float) -> list[StreamEvent]:
    return [TradeTick("A.US", at(s), 10.0, 1, "fake") for s in seconds]


def test_ticks_go_on_while_a_write_waits_for_the_lane():
    lane, lake = HeldLane(), _Lake()
    clock = FakeClock(at(-1))
    events = _trades(1, 61, 122, 183, 244, 305)
    seen: list[StreamEvent] = []

    def on_event(event: StreamEvent) -> None:
        seen.append(event)
        if len(seen) == len(events):
            lane.free.set()  # the long job ends only after the last tick

    runner = StreamRunner(
        FakeSource([events], clock, finite=True),
        _settings(),
        store=LaneBarSink(lane.run, lambda: lake),  # type: ignore[arg-type]
        clock=clock,
        subscribers=[on_event],
    )
    health = runner.run()
    assert lane.gave_up == 0
    assert health.bars_written == 6 and lake.bar_store.rows == 6
    assert health.write_errors == 0


def test_a_refill_through_the_lane_does_not_hold_up_the_ticks_either():
    from stonks.streaming.base import StreamDisconnectedError

    lane, lake = HeldLane(), _Lake()
    clock = FakeClock(at(-1))
    first, second = _trades(1, 30), _trades(300, 361, 422, 483)
    seen: list[StreamEvent] = []
    refills: list[tuple[datetime, datetime]] = []

    class Rest:
        def backfill(self, tickers, start, end):
            refills.append((start, end))
            return len(tickers)

    def on_event(event: StreamEvent) -> None:
        seen.append(event)
        if event is second[-1]:
            lane.free.set()

    source = FakeSource([[*first, StreamDisconnectedError("dropped")], second], clock)
    runner = StreamRunner(
        source,
        _settings(backfill=True, backfill_delay_seconds=0),
        store=LaneBarSink(lane.run, lambda: lake),  # type: ignore[arg-type]
        backfiller=LaneBackfiller(lane.run, lambda: lake, lambda _lake: Rest()),  # type: ignore[arg-type]
        clock=clock,
        sleep=lambda _s: None,
        subscribers=[on_event],
    )
    source.runner = runner
    health = runner.run()
    assert lane.gave_up == 0
    assert refills == [(at(30), at(300))]
    assert health.backfills_ok == 1 and health.gaps[0].backfilled is True


@pytest.mark.parametrize("waits", [LaneBarSink, LaneBackfiller])
def test_lane_work_says_it_may_wait(waits):
    assert waits.waits is True
