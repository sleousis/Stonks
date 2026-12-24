"""The usual full-market volume of a minute (REQ-LEAD-LIVE-11)."""

from __future__ import annotations

import copy
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.core.stream import StreamBar
from stonks.features.usual_volume import (
    LakeUsualVolumes,
    UsualVolume,
    effective_volume,
    full_volume,
)
from stonks.scheduling.calendar import get_calendar
from stonks.streaming.writer import BarWriter
from tests.unit.engine.minute_lake import minute_lake

TODAY = date(2026, 9, 28)


def sessions_before(n: int) -> list[date]:
    cal, day, out = get_calendar("XNYS"), TODAY, []
    for _ in range(n):
        day = cal.previous_session(day).date
        out.append(day)
    return out


def rows(day: date, volumes: list[float], ticker="AAA.US") -> list[dict[str, object]]:
    s = get_calendar("XNYS").session(day)
    assert s is not None
    first = s.open.replace(tzinfo=None)
    return [
        {
            "ticker": ticker,
            "timestamp": first + timedelta(minutes=i),
            "open": 10.0,
            "high": 10.0,
            "low": 10.0,
            "close": 10.0,
            "adj_close": 10.0,
            "volume": v,
        }
        for i, v in enumerate(volumes)
        if v is not None
    ]


@pytest.fixture
def lake():
    days = sessions_before(6)
    data = [r for i, d in enumerate(days) for r in rows(d, [100.0 * (i + 1), 10.0])]
    with_lake = minute_lake(pd.DataFrame(data))
    yield with_lake
    with_lake.close()


OPEN = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)


def test_the_median_of_the_same_minute_over_the_last_sessions(lake):
    usual = UsualVolume(lake)
    assert usual.at("AAA.US", OPEN) == 350.0
    assert usual.at("AAA.US", OPEN + timedelta(minutes=1)) == 10.0
    # a minute no session traded is quiet, not unknown
    assert usual.at("AAA.US", OPEN + timedelta(minutes=5)) == 0.0


def test_no_answer_without_enough_history_or_outside_the_session(lake):
    assert UsualVolume(lake, min_sessions=7).at("AAA.US", OPEN) is None
    assert UsualVolume(lake).at("ZZZ.US", OPEN) is None
    assert UsualVolume(lake).at("AAA.US", OPEN - timedelta(minutes=1)) is None


def test_streamed_bars_never_count_as_history(lake):
    # the stream wrote one venue's volume over the last session's open
    last = sessions_before(1)[0]
    at = datetime.combine(last, OPEN.time(), UTC)
    w = BarWriter(lake.bar_store)
    w.add([StreamBar("AAA.US", at, Interval.MIN_1, 10, 10, 10, 10, 1, "x", False, "venue")])
    w.flush()
    # five final opens are left: 200 to 600
    assert UsualVolume(lake).at("AAA.US", OPEN) == 400.0
    # the next minute of that session is final and still counts
    assert UsualVolume(lake, min_sessions=6).at("AAA.US", OPEN + timedelta(minutes=1)) == 10.0
    # and too few sessions knowing a minute is no answer, never a quiet minute
    assert UsualVolume(lake, min_sessions=6).at("AAA.US", OPEN) is None


def test_a_later_session_is_never_read(lake):
    lake.upsert_bars(pd.DataFrame(rows(TODAY, [9_999.0])), interval=Interval.MIN_1)
    assert UsualVolume(lake).at("AAA.US", OPEN) == 350.0


def test_the_volume_a_fill_may_use():
    assert effective_volume(5.0, "full", 100.0) == 5.0
    assert effective_volume(5.0, "venue", 100.0) == 100.0
    assert effective_volume(0.0, "none", 100.0) == 100.0
    # one venue alone was busier than the market usually is
    assert effective_volume(500.0, "venue", 100.0) == 500.0
    assert effective_volume(5.0, "venue", None) == 5.0


def test_a_streamed_session_reads_with_the_usual_volume(lake):
    w = BarWriter(lake.bar_store)
    w.add(
        [
            StreamBar("AAA.US", OPEN, Interval.MIN_1, 10, 10, 10, 10, 3, "x", False, "venue"),
            StreamBar(
                "AAA.US", OPEN + timedelta(minutes=1), Interval.MIN_1, 10, 10, 10, 10, 4,
                "x", False, "full",
            ),
        ]
    )  # fmt: skip
    w.flush()
    first = OPEN.replace(tzinfo=None)
    frame = lake.get_bars("AAA.US", Interval.MIN_1, first, first + timedelta(minutes=5))
    out = full_volume(lake, "AAA.US", frame, Interval.MIN_1, UsualVolume(lake))
    assert list(out["volume"]) == [350.0, 4.0]
    # final bars come back untouched
    before = lake.get_bars("AAA.US", Interval.MIN_1, datetime(2026, 1, 1), first)
    before = before[before["timestamp"] < first]
    assert full_volume(lake, "AAA.US", before, Interval.MIN_1, UsualVolume(lake)) is before


def test_a_strategy_keeps_the_answers_per_lake_and_can_be_copied(lake):
    memo = LakeUsualVolumes()
    assert memo.for_lake(lake, Interval.MIN_1).at("AAA.US", OPEN) == 350.0
    again = memo.for_lake(lake, Interval.MIN_1)
    lake.con.execute("DELETE FROM bars")
    assert again.at("AAA.US", OPEN) == 350.0
    copy.deepcopy(memo)
