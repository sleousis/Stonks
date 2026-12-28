"""The bar days behind a journal leg's excursions, in one pass over arrays
(REQ-BOOKS-PERF-3: a 50,000-fill journal read stays within 5 s)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pandas as pd

from stonks.backtest.trades import Excursions, _ns


def _bars(days: list[str]) -> pd.DataFrame:
    return pd.DataFrame(
        {
            "ticker": "AAA.US",
            "timestamp": pd.to_datetime(days, utc=True),
            "open": 10.0,
            "high": 11.0,
            "low": 9.0,
            "close": 10.0,
        }
    )


def test_the_span_gives_the_first_and_last_day_and_the_widest_gap():
    ex = Excursions(_bars(["2026-03-02", "2026-03-03", "2026-03-09", "2026-03-10"]))
    start = datetime(2026, 3, 1, tzinfo=UTC)
    end = datetime(2026, 3, 31, 23, 59, tzinfo=UTC)
    assert ex.day_span("AAA.US", start, end) == (date(2026, 3, 2), date(2026, 3, 10), 6)
    # The same days the slower per-bar list gives.
    days = ex.days("AAA.US", start, end)
    assert (days[0], days[-1]) == (date(2026, 3, 2), date(2026, 3, 10))


def test_one_bar_has_no_gap_and_no_bars_is_none():
    ex = Excursions(_bars(["2026-03-02"]))
    day = datetime(2026, 3, 2, tzinfo=UTC)
    assert ex.day_span("AAA.US", day, day.replace(hour=23)) == (date(2026, 3, 2),) * 2 + (0,)
    assert (
        ex.day_span("AAA.US", datetime(2026, 4, 1, tzinfo=UTC), datetime(2026, 4, 2, tzinfo=UTC))
        is None
    )
    assert ex.day_span("ZZZ.US", day, day) is None


def test_nanoseconds_of_a_moment_match_pandas():
    for moment in (
        datetime(2026, 3, 2, 15, 30, 12, 345678, tzinfo=UTC),
        datetime(2026, 3, 2, 15, 30),  # naive reads as UTC
        datetime(1999, 12, 31, 23, 59, 59, 999999, tzinfo=UTC),
        pd.Timestamp("2026-03-02T15:30:00.000000001Z"),
    ):
        assert _ns(moment) == pd.Timestamp(moment).as_unit("ns").value
