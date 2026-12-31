"""Calendar screen metrics (REQ-UNIV-SCR-8) and the range of a filter's
metric among the candidates (REQ-UNIV-SCR-20)."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow
from stonks.ingest.data_dependencies import kinds_for_metrics
from stonks.screener import ScreenSpec, TooManyCandidates, run_screen
from stonks.screener.cache import data_stamp
from stonks.screener.data import ScreenData
from stonks.screener.engine import metric_ranges
from stonks.screener.spec import MetricFilter
from tests.fixtures.screener import seed_market

AS_OF = date(2024, 6, 3)
Q2 = date(2024, 6, 30)


@pytest.fixture
def market(lake):
    return seed_market(lake)


@pytest.fixture
def store(market) -> CalendarStore:
    return CalendarStore(market)


def _report(store, ticker: str, day: date, seen: datetime, period: date = Q2) -> None:
    row = EarningsEventRow(ticker=ticker, period_end=period, report_date=day)
    store.upsert_earnings([row], source="fake", known_at=seen)


def _days(lake, as_of: date = AS_OF) -> dict[str, float]:
    return ScreenData(lake, ["AAA.US", "BBB.US"], as_of).metric("days_to_earnings")


def test_reports_within_seven_days(market, store):
    may = datetime(2024, 5, 1)
    _report(store, "AAA.US", date(2024, 6, 10), may)
    _report(store, "BBB.US", date(2024, 6, 11), may)
    spec = ScreenSpec(filters=[MetricFilter(metric="days_to_earnings", max=7)])
    result = run_screen(market, spec, AS_OF)
    assert [(r.ticker, r.values["days_to_earnings"]) for r in result.rows] == [("AAA.US", 7)]
    on_the_day = run_screen(market, spec, date(2024, 6, 10))
    assert [r.values["days_to_earnings"] for r in on_the_day.rows] == [0, 1]
    assert run_screen(market, spec, date(2024, 6, 12)).matched == 0


def test_only_dates_known_on_the_screen_date_count(market, store):
    _report(store, "AAA.US", date(2024, 6, 10), datetime(2024, 5, 1))
    _report(store, "AAA.US", date(2024, 6, 20), datetime(2024, 6, 3, 18))  # seen that day
    _report(store, "AAA.US", date(2024, 6, 5), datetime(2024, 6, 4))  # seen the day after
    assert _days(market, date(2024, 6, 2)) == {"AAA.US": 8}
    assert _days(market) == {"AAA.US": 17}
    assert _days(market, date(2024, 6, 4)) == {"AAA.US": 1}
    assert _days(market, date(2024, 4, 30)) == {}


def test_a_withdrawn_report_stops_counting_from_that_day(market, store):
    _report(store, "AAA.US", date(2024, 6, 10), datetime(2024, 5, 1))
    other = EarningsEventRow(ticker="BBB.US", period_end=Q2, report_date=date(2024, 6, 12))
    window = (date(2024, 6, 1), date(2024, 6, 30))
    seen = datetime(2024, 6, 3, 20)
    before = data_stamp(market)
    assert store.withdraw_unlisted("earnings", [other], *window, source="fake", known_at=seen) == 1
    assert data_stamp(market) != before
    assert _days(market, date(2024, 6, 2)) == {"AAA.US": 8}
    assert _days(market) == {}
    _report(store, "AAA.US", date(2024, 6, 10), datetime(2024, 6, 5))
    assert _days(market) == {}  # it was not listed that evening
    assert _days(market, date(2024, 6, 5)) == {"AAA.US": 5}


def test_days_to_ex_dividend(market, store):
    store.upsert_dividends(
        [
            DividendEventRow(ticker="AAA.US", ex_date=date(2024, 6, 1)),
            DividendEventRow(ticker="AAA.US", ex_date=date(2024, 6, 6)),
            DividendEventRow(ticker="AAA.US", ex_date=date(2024, 9, 6)),
        ],
        source="fake",
        known_at=datetime(2024, 5, 1),
    )
    data = ScreenData(market, ["AAA.US", "BBB.US"], AS_OF)
    assert data.metric("days_to_ex_dividend") == {"AAA.US": 3}


def test_a_calendar_metric_asks_for_the_calendars():
    assert kinds_for_metrics(["days_to_earnings"]) == ("calendars",)
    assert kinds_for_metrics(["days_to_earnings", "pe_ratio"]) == ("fundamentals", "calendars")


def test_a_result_gives_the_range_of_each_filter_before_the_filters(market):
    spec = ScreenSpec(filters=[MetricFilter(metric="price", min=1e9)])
    result = run_screen(market, spec, AS_OF)
    assert result.matched == 0
    [got] = result.metric_ranges
    assert got.metric == "price" and got.count == result.candidates
    assert got.min is not None and got.max is not None and 0 < got.min < got.max < 1e9


def test_ranges_ignore_the_filters_and_keep_the_cap(market):
    spec = ScreenSpec(
        sectors=["Tech"], filters=[MetricFilter(metric="price", min=1e9)], base_currency="USD"
    )
    out = metric_ranges(market, spec, ["price", "days_to_earnings"], AS_OF)
    assert (out.candidates, out.base_currency) == (2, "USD")
    price, earnings = out.ranges
    assert price.count == 2
    assert (earnings.min, earnings.max, earnings.count) == (None, None, 0)
    with pytest.raises(TooManyCandidates):
        metric_ranges(market, spec, ["price"], AS_OF, max_candidates=1)
