"""A stream gap whose refill failed is asked for again until it is filled
(REQ-ADV-STREAM-6)."""

from __future__ import annotations

from contextlib import nullcontext
from datetime import UTC, datetime, timedelta

import pytest

from stonks.core.stream import QuoteTick, TradeTick
from stonks.ingest.pipeline import IngestRunResult
from stonks.ingest.quality import RunQuality, SeriesWarning
from stonks.scheduling.metrics import render_prometheus
from stonks.streaming.base import BackfillError
from stonks.streaming.health import StreamHealth, stream_metric_families
from stonks.streaming.lane import LaneBackfiller
from stonks.streaming.runner import PipelineBackfiller, StreamRunner
from stonks.streaming.settings import StreamingSettings
from tests.fakes.live_feed import Dropped, LiveFeed, WallClock

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
TICKERS = ["A.US", "B.US"]


def at(seconds: float) -> datetime:
    return M0 + timedelta(seconds=seconds)


def ticks(start: int, stop: int, step: int = 20) -> list[TradeTick]:
    return [
        TradeTick(t, at(s), 10.0, 1, "live-feed") for s in range(start, stop, step) for t in TICKERS
    ]


class Rest:
    """The vendor's REST answer, one per call: an error to raise, or the
    tickers that came back empty-handed, or ``None`` when all is well."""

    def __init__(self, clock: WallClock, *answers: BaseException | None, then=None) -> None:
        self.clock = clock
        self.answers = list(answers)
        self.then = then
        self.calls: list[tuple[list[str], datetime, datetime]] = []
        self.at: list[float] = []

    def backfill(self, tickers, start, end):
        self.calls.append((list(tickers), start, end))
        self.at.append((self.clock.now() - M0).total_seconds())
        answer = self.answers.pop(0) if self.answers else self.then
        if answer is not None:
            raise answer
        return len(tickers)


def run(events, rest: Rest, clock: WallClock, *, until: float, **kw) -> StreamHealth:
    cfg = StreamingSettings.model_validate(
        {"tickers": TICKERS, "backfill_delay_seconds": 0, "bar_grace_seconds": 0} | kw
    )
    feed = LiveFeed(clock, events, until=at(until), heartbeat_seconds=20)
    runner = StreamRunner(feed, cfg, backfiller=rest, clock=clock, sleep=clock.advance)
    feed.on_end = runner.stop
    return runner.run()


def dropped(*, back: int, stop: int) -> list:
    """One minute of prices, a dropped connection, prices again from ``back``."""
    return [*ticks(0, 60), Dropped(at(back)), *ticks(back, stop)]


def test_a_failed_refill_is_asked_again_until_it_is_filled():
    clock = WallClock(M0)
    rest = Rest(clock, RuntimeError("vendor down"))
    health = run(dropped(back=600, stop=7800), rest, clock, until=7800)
    assert rest.calls == [(TICKERS, at(40), at(600))] * 2
    assert health.gaps[0].backfilled is True
    assert (health.backfills_failed, health.backfills_ok, health.gaps_open) == (1, 1, 0)


def test_the_wait_between_two_tries_grows_and_stays_bounded():
    clock = WallClock(M0)
    rest = Rest(clock, then=RuntimeError("vendor down"))
    health = run(dropped(back=600, stop=60 * 200), rest, clock, until=60 * 200)
    waits = [round((b - a) / 60) for a, b in zip(rest.at, rest.at[1:], strict=False)]
    assert waits[:4] == [2, 4, 8, 15] and set(waits[3:]) == {15}
    # still open, and it says so
    assert health.gaps[0].backfilled is False and health.gaps_open == 1
    assert health.snapshot()["gaps_open"] == 1
    assert 'stonks_stream_gaps_open{source="live-feed"} 1' in render_prometheus(
        stream_metric_families(health)
    )


def test_a_new_gap_waits_the_first_wait_after_an_old_one_was_given_up():
    clock = WallClock(M0)
    rest = Rest(clock, then=RuntimeError("vendor down"))
    events = [*dropped(back=600, stop=9000), Dropped(at(9300)), *ticks(9300, 10_800)]
    run(events, rest, clock, until=10_800, refill_retry_hours=1)
    new = [s for s in rest.at if s >= 9300]
    assert round((new[1] - new[0]) / 60) == 2


def test_a_gap_nobody_could_fill_is_given_up_after_the_session():
    clock = WallClock(M0)
    rest = Rest(clock, then=RuntimeError("vendor down"))
    health = run(
        dropped(back=600, stop=3600 * 6), rest, clock, until=3600 * 6, refill_retry_hours=2
    )
    assert 600 + 3600 < rest.at[-1] <= 600 + 2 * 3600
    assert health.gaps_open == 1  # given up, never called filled


def test_only_the_tickers_that_failed_are_asked_again():
    clock = WallClock(M0)
    rest = Rest(clock, BackfillError("B.US failed", failed=["B.US"]))
    health = run(dropped(back=600, stop=1200), rest, clock, until=1200)
    assert [c[0] for c in rest.calls] == [TICKERS, ["B.US"]]
    assert health.gaps[0].backfilled is True and health.gaps_open == 0


def test_a_gap_the_vendor_has_no_bars_for_stays_open_and_is_not_asked_again():
    """The vendor answered: asking every few minutes would not change it."""
    clock = WallClock(M0)
    rest = Rest(clock, BackfillError("no bars", empty=["B.US"]))
    health = run(dropped(back=600, stop=7800), rest, clock, until=7800)
    assert len(rest.calls) == 1
    (gap,) = health.gaps
    assert (gap.backfilled, gap.tickers) == (False, ("B.US",))
    assert (health.gaps_open, health.backfills_failed) == (1, 1)


def test_a_failed_ticker_is_asked_again_beside_an_empty_one():
    clock = WallClock(M0)
    rest = Rest(clock, BackfillError("half", failed=["A.US"], empty=["B.US"]))
    health = run(dropped(back=600, stop=1200), rest, clock, until=1200)
    assert [c[0] for c in rest.calls] == [TICKERS, TICKERS]
    assert health.gaps_open == 0


def test_several_failed_gaps_are_filled_with_one_call():
    """The vendor is asked by whole days, so one answer fills them all."""
    clock = WallClock(M0)
    down = RuntimeError("vendor down")
    rest = Rest(clock, down, down)
    events = [
        *dropped(back=200, stop=230),
        Dropped(at(300)),
        *ticks(300, 1200),
    ]
    health = run(events, rest, clock, until=1200)
    assert [(c[1], c[2]) for c in rest.calls] == [
        (at(40), at(200)),
        (at(220), at(300)),
        (at(40), at(300)),
    ]
    assert [g.backfilled for g in health.gaps] == [True, True]


def test_minutes_of_delayed_prices_are_asked_again_too():
    clock = WallClock(M0)
    rest = Rest(clock, RuntimeError("vendor down"))
    quotes = [
        QuoteTick("A.US", at(s), None, None, last=10.0, delayed=True, source="live-feed")
        for s in range(0, 420, 20)
    ]
    health = run(
        quotes,
        rest,
        clock,
        until=425,
        accept_delayed_quotes=True,
        delayed_backfill_seconds=120,
        tickers=["A.US"],
    )
    assert rest.calls[0][1:] == (at(0), at(120))
    assert (at(0), at(120)) in [c[1:] for c in rest.calls[1:]]
    assert all(g.backfilled for g in health.gaps)


def test_a_refill_waits_for_the_stream_bars_it_must_follow():
    """The vendor's bars land last. Stream bars that could not be written yet
    would overwrite them, so the refill waits for the store."""
    clock = WallClock(M0)
    rest = Rest(clock)
    writes: list[int] = []

    class Store:
        def upsert(self, frame):
            writes.append(len(rest.calls))
            if clock.now() < at(650):
                raise OSError("busy")
            return len(frame)

        def delete(self, ticker, interval, timestamps):  # pragma: no cover - unused
            return 0

    cfg = StreamingSettings.model_validate(
        {"tickers": TICKERS, "backfill_delay_seconds": 0, "bar_grace_seconds": 0}
    )
    feed = LiveFeed(clock, dropped(back=600, stop=1200), until=at(1200))
    runner = StreamRunner(
        feed, cfg, store=Store(), backfiller=rest, clock=clock, sleep=clock.advance
    )
    feed.on_end = runner.stop
    health = runner.run()
    assert len(rest.calls) == 1 and rest.at[0] > 650
    assert health.gaps[0].backfilled is True


# ---- who failed ---------------------------------------------------------------------


class _Pipe:
    def __init__(self, ok: int, failed: tuple[str, ...], empty: tuple[str, ...] = ()) -> None:
        quality = RunQuality(warnings=[SeriesWarning(t, "no_data", 0) for t in empty])
        self.result = IngestRunResult(
            1, "intraday:1m", "partial", ok, len(failed), quality.to_dict(), failed
        )

    def run_intraday_bars(self, tickers, interval, since=None, until=None):
        return self.result


@pytest.mark.parametrize("ok", [0, 1])
def test_the_rest_ingest_names_the_tickers_that_failed(ok):
    filler = PipelineBackfiller(_Pipe(ok, ("B.US",)))  # type: ignore[arg-type]
    with pytest.raises(BackfillError, match="REST backfill") as err:
        filler.backfill(TICKERS, at(0), at(60))
    assert err.value.failed == ("B.US",)


def test_an_empty_answer_is_not_a_filled_gap():
    filler = PipelineBackfiller(_Pipe(2, (), ("B.US",)))  # type: ignore[arg-type]
    with pytest.raises(BackfillError, match="no bars for 1 of 2") as err:
        filler.backfill(TICKERS, at(0), at(60))
    assert (err.value.failed, err.value.empty) == ((), ("B.US",))


def test_the_write_lane_passes_the_failed_tickers_on():
    inner = PipelineBackfiller(_Pipe(1, ("B.US",)))  # type: ignore[arg-type]
    lane = LaneBackfiller(lambda fn: fn(), lambda: nullcontext(None), lambda _lake: inner)  # type: ignore[arg-type]
    with pytest.raises(BackfillError) as err:
        lane.backfill(TICKERS, at(0), at(60))
    assert err.value.failed == ("B.US",)


def test_open_gaps_survive_the_status_row():
    from stonks.streaming.health import Gap

    health = StreamHealth(source="eodhd")
    health.add_gap(Gap(at(0), at(60), "stale", backfilled=False, tickers=("A.US",)))
    health.add_gap(Gap(at(90), at(120), "disconnect", backfilled=True))
    back = StreamHealth.from_snapshot(health.snapshot())
    assert back.snapshot() == health.snapshot()
    assert back.gaps_open == 1 and back.gaps[0].tickers == ("A.US",)


def test_an_open_gap_stays_in_the_status_when_many_later_ones_were_filled():
    from stonks.streaming.health import Gap

    health = StreamHealth(source="eodhd")
    missing = Gap(at(0), at(60), "disconnect", backfilled=False)
    health.add_gap(missing)
    for i in range(1, 100):
        health.add_gap(Gap(at(300 * i), at(300 * i + 60), "delayed", backfilled=True))
    assert health.gaps_open == 1 and health.gaps[0] is missing
    assert len(health.gaps) == health.gaps.maxlen and health.gaps[-1].start == at(300 * 99)
