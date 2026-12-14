"""Streamed bars pass the ingest quality checks (REQ-ADV-STREAM-12)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.ingest.quality import BarQualityChecker
from stonks.ingest.quality_config import DataQualityConfig
from stonks.streaming.quality import StreamQualityGate, lake_quarantine
from stonks.streaming.writer import BarWriter

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


def bar(minute: int, close: float, ticker: str = "A.US") -> StreamBar:
    return StreamBar(
        ticker,
        M0 + timedelta(minutes=minute),
        Interval.MIN_1,
        close,
        close * 1.001,
        close * 0.999,
        close,
        5,
    )


def wiggle(minute: int) -> float:
    """A calm series: small moves around 10."""
    return 10.0 + 0.01 * ((minute * 7) % 5)


def gate(lake) -> StreamQualityGate:
    return StreamQualityGate(
        BarQualityChecker(DataQualityConfig()), quarantine=lake_quarantine(lake), source="fake"
    )


def test_a_one_bar_spike_goes_to_quarantine_and_not_to_the_bars(lake):
    w = BarWriter(lake.bar_store, quality=gate(lake))
    w.add([bar(m, wiggle(m)) for m in range(30)])
    w.add([bar(30, 50.0), bar(31, wiggle(31)), bar(32, wiggle(32))])
    w.flush()
    got = lake.get_bars("A.US", Interval.MIN_1, LO, HI)
    assert len(got) == 32
    assert 50.0 not in set(got["close"])
    q = lake.quarantined_bars()
    assert list(q["ticker"]) == ["A.US"]
    assert list(q["reasons"]) == ["price_spike"]
    assert list(q["source"]) == ["fake"]
    assert q["run_id"].isna().all()
    assert w.bars_quarantined == 1
    assert w.bars_written == 32


def test_history_carries_over_between_flushes(lake):
    """The spike rule needs context: bars written earlier give it."""
    w = BarWriter(lake.bar_store, quality=gate(lake))
    w.add([bar(m, wiggle(m)) for m in range(30)])
    w.flush()
    w.add([bar(30, 50.0), bar(31, wiggle(31))])
    w.flush()
    assert w.bars_quarantined == 1
    assert len(lake.quarantined_bars()) == 1


def test_a_stored_spike_the_next_flush_takes_back_is_moved_out(lake):
    w = BarWriter(lake.bar_store, quality=gate(lake))
    w.add([bar(m, wiggle(m)) for m in range(30)] + [bar(30, 50.0)])
    w.flush()
    # the 50 is the newest bar: nothing yet shows it up, so it is stored
    assert 50.0 in set(lake.get_bars("A.US", Interval.MIN_1, LO, HI)["close"])
    w.add([bar(31, wiggle(31))])
    w.flush()
    got = lake.get_bars("A.US", Interval.MIN_1, LO, HI)
    assert 50.0 not in set(got["close"])
    assert list(lake.quarantined_bars()["reasons"]) == ["price_spike"]
    assert w.bars_quarantined == 1


def test_checks_off_writes_everything(lake):
    off = StreamQualityGate(
        BarQualityChecker(DataQualityConfig(enabled=False)), quarantine=lake_quarantine(lake)
    )
    w = BarWriter(lake.bar_store, quality=off)
    w.add([bar(m, wiggle(m)) for m in range(30)] + [bar(30, 50.0), bar(31, wiggle(31))])
    w.flush()
    assert len(lake.get_bars("A.US", Interval.MIN_1, LO, HI)) == 32
    assert w.bars_quarantined == 0


def test_a_failed_quarantine_write_is_counted_and_the_clean_bars_stay(lake):
    def broken(rows, interval):
        raise OSError("disk full")

    g = StreamQualityGate(BarQualityChecker(DataQualityConfig()), quarantine=broken)
    w = BarWriter(lake.bar_store, quality=g)
    w.add([bar(m, wiggle(m)) for m in range(30)] + [bar(30, 50.0), bar(31, wiggle(31))])
    w.flush()
    assert len(lake.get_bars("A.US", Interval.MIN_1, LO, HI)) == 31
    assert w.quarantine_errors == 1
