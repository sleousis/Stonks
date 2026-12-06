"""Reused tickers (universes/member_series.py): a member key whose stored
series starts well after the member's window began holds a later
company's bars, so the backtest must not trade it for that span."""

from __future__ import annotations

from datetime import date

import pandas as pd
import pytest

from stonks.store.lake import DuckDBLake
from stonks.universes.base import MembershipSpan
from stonks.universes.member_series import ReusedSpan, find_reused, reused_spans, without_reused
from tests.fixtures.universes import seed_daily_bars

HORIZON = date(1990, 1, 2)


def _first(**bars: date) -> dict[str, date]:
    return {"OLD.US": HORIZON, **{f"{k}.US": v for k, v in bars.items()}}


def test_bars_that_start_after_the_member_window_are_a_reused_ticker():
    # FB.US left in 2022 (Meta); a later fund took FB in 2025
    spans = [MembershipSpan("FB.US", date(2015, 1, 1), date(2022, 6, 9))]
    out = reused_spans(spans, _first(FB=date(2025, 6, 26)))
    assert out == [ReusedSpan("FB.US", date(2015, 1, 1), date(2022, 6, 9), date(2025, 6, 26))]


def test_bars_that_start_inside_the_member_window_are_a_reused_ticker():
    spans = [MembershipSpan("Q.US", date(2017, 8, 29), None)]
    out = reused_spans(spans, _first(Q=date(2024, 12, 31)))
    assert [s.ticker for s in out] == ["Q.US"]


def test_a_member_that_joins_at_its_listing_is_not_reused():
    spans = [
        MembershipSpan("NEW.US", date(2019, 3, 19), None),
        MembershipSpan("WI.US", date(2019, 3, 19), None),
    ]
    out = reused_spans(spans, _first(NEW=date(2019, 3, 13), WI=date(2019, 4, 1)))
    assert out == []


def test_each_span_is_judged_alone():
    spans = [
        MembershipSpan("FOX.US", date(2015, 9, 21), date(2019, 3, 19)),
        MembershipSpan("FOX.US", date(2019, 3, 19), None),
    ]
    out = reused_spans(spans, _first(FOX=date(2019, 3, 13)))
    assert [(s.ticker, s.start_date) for s in out] == [("FOX.US", date(2015, 9, 21))]


def test_history_cut_at_the_lakes_horizon_is_not_reused():
    # a free-tier lake holds one year: every series starts at its horizon
    spans = [MembershipSpan("A.US", date(2015, 1, 1), None)]
    out = reused_spans(spans, {"A.US": date(2025, 6, 2), "B.US": date(2025, 6, 2)})
    assert out == []


def test_a_member_without_bars_is_not_reused():
    spans = [MembershipSpan("GONE.US", date(2015, 1, 1), date(2016, 1, 1))]
    assert reused_spans(spans, _first()) == []


def test_without_reused_drops_only_the_reused_spans():
    spans = {
        "FOX.US": [(date(2015, 9, 21), date(2019, 3, 19)), (date(2019, 3, 19), None)],
        "A.US": [(date(2015, 1, 1), None)],
    }
    reused = [ReusedSpan("FOX.US", date(2015, 9, 21), date(2019, 3, 19), date(2019, 3, 13))]
    assert without_reused(spans, reused) == {
        "FOX.US": [(date(2019, 3, 19), None)],
        "A.US": [(date(2015, 1, 1), None)],
    }


@pytest.fixture(params=["duckdb", "parquet"])
def lake(request, tmp_path):
    lk = DuckDBLake(tmp_path / "lake.duckdb", bar_backend=request.param)
    lk.migrate()
    yield lk
    lk.close()


def test_find_reused_reads_membership_and_series_from_the_lake(lake):
    seed_daily_bars(lake, "A.US", date(2014, 1, 2), date(2014, 2, 28))
    seed_daily_bars(lake, "FB.US", date(2025, 6, 26), date(2025, 7, 31))
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "idx", "ticker": "A.US", "start_date": date(2015, 1, 1)},
                {
                    "universe_id": "idx",
                    "ticker": "FB.US",
                    "start_date": date(2015, 1, 1),
                    "end_date": date(2022, 6, 9),
                },
            ]
        )
    )
    out = find_reused(lake, "idx", ["A.US", "FB.US"], date(2026, 1, 2))
    assert out == [ReusedSpan("FB.US", date(2015, 1, 1), date(2022, 6, 9), date(2025, 6, 26))]


def _fetched(lake, ticker: str, start: date, end: date) -> None:
    lake.con.execute(
        "INSERT INTO bar_fetch_ranges VALUES (?, '1d', ?, ?, 'fake', 1, now())",
        [ticker, start, end],
    )


def test_a_series_the_lake_only_fetched_for_a_recent_window_is_not_reused(lake):
    # A.US was backfilled in full; the lab's data ensurer fetched B.US only
    # for its window (plus warm-up), so B.US starts where the fetch began,
    # not where the company's history begins
    seed_daily_bars(lake, "A.US", date(2014, 1, 2), date(2014, 2, 28))
    seed_daily_bars(lake, "B.US", date(2024, 11, 4), date(2024, 12, 31))
    _fetched(lake, "B.US", date(2024, 11, 1), date(2024, 12, 31))
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "idx", "ticker": "A.US", "start_date": date(2015, 1, 1)},
                {"universe_id": "idx", "ticker": "B.US", "start_date": date(2015, 1, 1)},
            ]
        )
    )
    assert find_reused(lake, "idx", ["A.US", "B.US"], date(2025, 1, 2)) == []


def test_a_series_fetched_from_long_before_its_first_bar_is_still_reused(lake):
    # the vendor was asked from 2015 and had nothing before 2025: reused
    seed_daily_bars(lake, "A.US", date(2014, 1, 2), date(2014, 2, 28))
    seed_daily_bars(lake, "FB.US", date(2025, 6, 26), date(2025, 7, 31))
    _fetched(lake, "FB.US", date(2015, 1, 1), date(2025, 7, 31))
    lake.upsert_universe_membership(
        pd.DataFrame(
            [
                {"universe_id": "idx", "ticker": "A.US", "start_date": date(2015, 1, 1)},
                {
                    "universe_id": "idx",
                    "ticker": "FB.US",
                    "start_date": date(2015, 1, 1),
                    "end_date": date(2022, 6, 9),
                },
            ]
        )
    )
    out = find_reused(lake, "idx", ["A.US", "FB.US"], date(2026, 1, 2))
    assert [r.ticker for r in out] == ["FB.US"]
