"""Stream writes through the app's write lane (REQ-ADV-STREAM-13)."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.stream_host import LAKE_WRITE_LANE, StreamHostService
from stonks.config import Settings
from stonks.core.clock import FakeClock
from stonks.core.interval import Interval
from stonks.core.stream import StreamBar, TradeTick
from stonks.streaming.lane import LaneBackfiller, LaneBarSink, lane_quarantine
from stonks.streaming.recorder import StreamRecorder
from stonks.streaming.writer import BarWriter

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


def bar(minute: int, close: float = 10.0) -> StreamBar:
    return StreamBar(
        "A.US", M0 + timedelta(minutes=minute), Interval.MIN_1, close, close, close, close, 5
    )


class FakeLane:
    """Runs each write at once and remembers it; ``busy`` refuses like a
    lane held by a long job."""

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.busy = False

    def run_in_lane(self, lane: str, fn: Callable[[], Any], *, timeout: float = 60.0) -> Any:
        if self.busy:
            raise ConflictError(f"the {lane} lane is busy with a running job; try again shortly")
        self.calls.append(lane)
        return fn()

    def run(self, fn: Callable[[], Any]) -> Any:
        return self.run_in_lane(LAKE_WRITE_LANE, fn)


def test_every_bar_write_goes_through_the_lane(lake):
    lane = FakeLane()
    sink = LaneBarSink(lane.run, lambda: nullcontext(lake))
    w = BarWriter(sink)
    w.add([bar(0), bar(1, 11.0)])
    assert w.flush() == 2
    assert lane.calls == [LAKE_WRITE_LANE]
    assert list(lake.get_bars("A.US", Interval.MIN_1, LO, HI)["close"]) == [10.0, 11.0]
    # the stream names itself as the writer through the lane too
    writers = lake.sql("SELECT source FROM bar_series_writes WHERE ticker = 'A.US'")
    assert list(writers["source"]) == ["stream"]
    assert sink.delete("A.US", Interval.MIN_1, [M0.replace(tzinfo=None)]) == 1
    assert lane.calls == [LAKE_WRITE_LANE, LAKE_WRITE_LANE]


def test_a_busy_lane_keeps_the_bars_for_the_next_flush(lake):
    lane = FakeLane()
    w = BarWriter(LaneBarSink(lane.run, lambda: nullcontext(lake)))
    w.add([bar(0)])
    lane.busy = True
    with pytest.raises(ConflictError):
        w.flush()
    assert w.pending == 1 and w.failed_flushes == 1
    lane.busy = False
    assert w.flush() == 1
    assert len(lake.get_bars("A.US", Interval.MIN_1, LO, HI)) == 1


def test_quarantine_and_backfill_go_through_the_lane(lake):
    import pandas as pd

    lane = FakeLane()
    sink = lane_quarantine(lane.run, lambda: nullcontext(lake))
    rows = pd.DataFrame(
        [
            {
                "ticker": "A.US",
                "timestamp": M0.replace(tzinfo=None),
                "open": 1.0,
                "high": 1.0,
                "low": 1.0,
                "close": 1.0,
                "adj_close": 1.0,
                "volume": 1,
                "reasons": "price_spike",
                "source": "stream:fake",
            }
        ]
    )
    assert sink(rows, Interval.MIN_1) == 1
    assert list(lake.quarantined_bars()["source"]) == ["stream:fake"]

    seen: list[Any] = []

    class Inner:
        def backfill(self, tickers, start, end):
            seen.append((list(tickers), start, end))
            return len(tickers)

    filler = LaneBackfiller(lane.run, lambda: nullcontext(lake), lambda _lake: Inner())
    assert filler.backfill(["A.US"], M0, M0 + timedelta(minutes=5)) == 1
    assert lane.calls == [LAKE_WRITE_LANE, LAKE_WRITE_LANE]
    assert seen == [(["A.US"], M0, M0 + timedelta(minutes=5))]


# ---- the stream inside the app ------------------------------------------------------


def _record(root) -> None:
    clock = FakeClock(M0)
    with StreamRecorder(root, clock=clock) as rec:
        for s, price in ((1, 10.0), (30, 11.0), (61, 12.0), (90, 13.0)):
            when = M0 + timedelta(seconds=s)
            clock.set(when)
            rec.write(TradeTick("A.US", when, price, 1, "fake"))


@pytest.fixture
def app_ctx(tmp_path) -> Iterator[AppContext]:
    base = Settings()
    _record(tmp_path / "rec")
    streaming = base.streaming.model_copy(
        update={
            "enabled": True,
            "run_in_app": True,
            "source": "replay",
            "tickers": ["A.US"],
            "backfill": False,
            "replay": base.streaming.replay.model_copy(update={"path": str(tmp_path / "rec")}),
        }
    )
    settings = base.model_copy(
        update={
            "lake": base.lake.model_copy(update={"path": tmp_path / "lake.duckdb"}),
            "state": base.state.model_copy(update={"path": tmp_path / "state.sqlite"}),
            "streaming": streaming,
        }
    )
    ctx = AppContext(settings)
    ctx.start()
    try:
        yield ctx
    finally:
        ctx.close()


def test_the_app_runs_the_stream_and_writes_through_the_lane(app_ctx):
    lane = FakeLane()
    # a replay drives a fake clock, as the engine's replay does
    host = StreamHostService(app_ctx, lane, clock=FakeClock(M0))
    host.start_hosted()
    assert host._thread is not None
    host._thread.join(30)
    assert not host.running()
    assert host.error is None
    health = host.health()
    assert health is not None and health.state == "stopped"
    assert health.bars_written == 2
    assert lane.calls and set(lane.calls) == {LAKE_WRITE_LANE}
    with app_ctx.lake() as lake:
        got = lake.get_bars("A.US", Interval.MIN_1, LO, HI)
    assert list(got["close"]) == [11.0, 13.0]


def test_off_unless_enabled_and_run_in_app(app_ctx):
    app_ctx.settings.streaming.run_in_app = False
    host = StreamHostService(app_ctx, FakeLane())
    host.start_hosted()
    assert host.health() is None and not host.running()


def test_a_stream_that_cannot_start_never_stops_the_app(app_ctx):
    def broken():
        raise RuntimeError("no such source")

    host = StreamHostService(app_ctx, FakeLane(), build=broken)
    host.start_hosted()
    assert host.error is not None and "no such source" in host.error
    host.stop_hosted()  # nothing to stop, no error
