"""Streamed bars pass the ingest quality checks before the bar store, and
their rejects go to ``quarantined_bars`` (REQ-DATA-INT-5)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.ingest.quality import BarQualityChecker, quarantined_bars
from stonks.streaming.quality import StreamQualityGate, lake_quarantine
from stonks.streaming.writer import BarWriter

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


def _bar(minute: int, close: float = 10.0) -> StreamBar:
    return StreamBar(
        "A.US",
        M0 + timedelta(minutes=minute),
        Interval.MIN_1,
        close,
        close * 1.001,
        close * 0.999,
        close,
        5,
    )


def _steady(first: int, count: int) -> list[StreamBar]:
    return [_bar(m) for m in range(first, first + count)]


def _writer(lake, *, sink: bool = True) -> BarWriter:
    return BarWriter(
        lake.bar_store,
        quality=StreamQualityGate(
            BarQualityChecker(),
            quarantine=lake_quarantine(lake) if sink else None,
            source="eodhd_ws",
        ),
    )


def _stored(lake):
    return lake.get_bars("A.US", Interval.MIN_1, LO, HI)


def test_a_one_bar_spike_is_quarantined_not_stored(lake):
    w = _writer(lake)
    w.add([*_steady(0, 25), _bar(25, 20.0), *_steady(26, 3)])
    assert w.flush() == 28
    assert 20.0 not in set(_stored(lake)["close"])
    q = quarantined_bars(lake, ticker="A.US")
    assert len(q) == 1
    assert q["reasons"].iloc[0] == "price_spike"
    assert q["interval"].iloc[0] == "1m"
    assert q["source"].iloc[0] == "eodhd_ws"
    assert q["run_id"].isna().all()
    assert w.bars_quarantined == 1 and w.bars_written == 28


def test_earlier_flushes_are_the_history_of_the_next(lake):
    w = _writer(lake)
    w.add(_steady(0, 25))
    w.flush()
    w.add([_bar(25, 20.0), _bar(26)])
    assert w.flush() == 1
    assert len(quarantined_bars(lake, ticker="A.US")) == 1


def test_a_stored_last_bar_shown_to_be_a_spike_is_removed(lake):
    w = _writer(lake)
    w.add([*_steady(0, 25), _bar(25, 20.0)])
    w.flush()  # the spike is the last bar: nothing yet shows it reverts
    assert 20.0 in set(_stored(lake)["close"])
    w.add([_bar(26)])
    w.flush()
    assert 20.0 not in set(_stored(lake)["close"])
    q = quarantined_bars(lake, ticker="A.US")
    assert list(q["close"]) == [20.0]
    assert w.bars_quarantined == 1


def test_without_a_sink_spikes_are_still_kept_out_of_the_store(lake):
    w = _writer(lake, sink=False)
    w.add([*_steady(0, 25), _bar(25, 20.0), _bar(26)])
    assert w.flush() == 26
    assert 20.0 not in set(_stored(lake)["close"])
    assert quarantined_bars(lake, ticker="A.US").empty
    assert w.bars_quarantined == 1


def test_a_writer_without_checks_stores_everything(lake):
    w = BarWriter(lake.bar_store)
    w.add([*_steady(0, 25), _bar(25, 20.0), _bar(26)])
    assert w.flush() == 27


def test_build_runner_checks_quality_when_it_has_the_lake(lake, tmp_path):
    from stonks.config import Settings
    from stonks.streaming.runner import build_runner

    settings = Settings()
    settings.streaming.tickers = ["A.US"]
    settings.streaming.backfill = False
    settings.streaming.source = "replay"
    settings.streaming.replay.path = str(tmp_path)
    runner = build_runner(settings, lake=lake)
    assert runner.writer is not None
    assert runner.writer.quality is not None
    assert runner.writer.quality.quarantine is not None
