"""What a streamed bar's volume covers, and the vendor's final bars taking
its place (REQ-LEAD-LIVE-11)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.stream import QuoteTick, StreamBar, TradeTick
from stonks.store import stream_bars
from stonks.store.lake import DuckDBLake
from stonks.store.pit import PointInTimeLake
from stonks.streaming.bars import BarBuilder
from stonks.streaming.writer import BarWriter

M0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)
N0 = M0.replace(tzinfo=None)
ONE = timedelta(minutes=1)
LO, HI = datetime(2026, 1, 1), datetime(2027, 1, 1)


@pytest.fixture(params=["duckdb", "parquet"])
def any_lake(request, tmp_path):
    lake = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lake.migrate()
    yield lake
    lake.close()


def bar(minute: int, coverage="venue", ticker="A.US") -> StreamBar:
    at = M0 + minute * ONE
    return StreamBar(ticker, at, Interval.MIN_1, 10, 11, 9, 10, 5, "eodhd", False, coverage)


def final(minute: int, volume: float = 900.0, ticker="A.US") -> dict[str, object]:
    return {
        "ticker": ticker,
        "timestamp": N0 + minute * ONE,
        "open": 10.0,
        "high": 11.0,
        "low": 9.0,
        "close": 10.0,
        "adj_close": 10.0,
        "volume": volume,
    }


def covers(lake, ticker="A.US"):
    return lake.stream_coverage(ticker, Interval.MIN_1, LO, HI)


def test_a_streamed_bar_records_what_its_volume_covers(any_lake):
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0), bar(1, "none"), bar(2, "full")])
    w.flush()
    assert covers(any_lake) == {N0: "venue", N0 + ONE: "none", N0 + 2 * ONE: "full"}
    assert list(any_lake.get_bars("A.US", Interval.MIN_1, LO, HI)["volume"]) == [5, 5, 5]


def test_the_vendors_final_bar_takes_the_streamed_ones_place(any_lake):
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0), bar(1)])
    w.flush()
    any_lake.upsert_bars(pd.DataFrame([final(0)]), interval=Interval.MIN_1)
    assert covers(any_lake) == {N0 + ONE: "venue"}
    got = any_lake.get_bars("A.US", Interval.MIN_1, LO, HI)
    assert list(got["volume"]) == [900, 5]


def test_a_final_bar_streamed_again_counts_as_streamed(any_lake):
    any_lake.upsert_bars(pd.DataFrame([final(0)]), interval=Interval.MIN_1)
    assert covers(any_lake) == {}
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0)])
    w.flush()
    assert covers(any_lake) == {N0: "venue"}


def test_daily_bars_never_touch_the_table(any_lake):
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0)])
    w.flush()
    day = final(0) | {"timestamp": datetime(2026, 9, 28)}
    any_lake.upsert_bars(pd.DataFrame([day]), interval=Interval.DAY_1)
    assert covers(any_lake) == {N0: "venue"}


def test_the_days_that_wait_for_final_bars(any_lake):
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0), bar(1), bar(0, ticker="B.US"), bar(24 * 60)])
    w.flush()
    con = any_lake.con
    assert stream_bars.pending(con, before=datetime(2026, 9, 29)) == {
        date(2026, 9, 28): ["A.US", "B.US"]
    }
    assert stream_bars.stamps(con, "A.US", "1m", date(2026, 9, 28)) == [N0, N0 + ONE]
    stream_bars.forget(con, "A.US", "1m", [N0])
    assert stream_bars.stamps(con, "A.US", "1m", date(2026, 9, 28)) == [N0 + ONE]


def test_a_decision_sees_the_coverage_of_closed_bars_only(any_lake):
    w = BarWriter(any_lake.bar_store)
    w.add([bar(0), bar(1), bar(2)])
    w.flush()
    view = PointInTimeLake(any_lake, N0 + ONE, decision_interval=Interval.MIN_1)
    assert set(view.stream_coverage("A.US", Interval.MIN_1, LO, HI)) == {N0, N0 + ONE}


# ---- the builder -------------------------------------------------------------------------


def test_the_builder_takes_the_coverage_from_the_source():
    b = BarBuilder(coverage=lambda t: "full" if t == "A.US" else "venue")
    b.on_event(TradeTick("A.US", M0, 10.0, 1))
    b.on_event(TradeTick("B.US", M0, 10.0, 1))
    assert {x.ticker: x.coverage for x in b.drain()} == {"A.US": "full", "B.US": "venue"}


def test_a_feed_that_does_not_say_never_reads_as_the_whole_market():
    b = BarBuilder()
    b.on_event(TradeTick("A.US", M0, 10.0, 1))
    assert [x.coverage for x in b.drain()] == ["venue"]


def test_a_bar_of_quotes_alone_has_no_volume():
    b = BarBuilder(coverage=lambda _t: "full")
    b.on_event(QuoteTick("A.US", M0, 9.9, 10.1))
    assert [(x.coverage, x.volume) for x in b.drain()] == [("none", 0)]
