"""Confirmed and estimated report dates from a second source
(REQ-UNIV-CAL-5): what the refresh marks, what it leaves alone, and how it
gives up on a source that is down."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from stonks.calendars.date_status import DateStatusReport, update_date_status
from stonks.calendars.settings import CalendarsSettings
from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import EarningsDateRow, EarningsEventRow
from stonks.ingest.sources.base import DataSourceError, UnsupportedCapabilityError

TODAY = date(2026, 10, 1)
END = date(2026, 11, 5)
Q3 = date(2026, 9, 30)
T1 = datetime(2026, 10, 1, 6)
T2 = datetime(2026, 10, 2, 6)


class Dates:
    """A source that answers from a table; an exception is raised."""

    def __init__(self, answers):
        self.answers = answers
        self.asked = []

    def fetch_earnings_date(self, ticker):
        self.asked.append(ticker)
        got = self.answers.get(ticker)
        if isinstance(got, Exception):
            raise got
        return got


def _says(ticker, day, status):
    return EarningsDateRow(ticker=ticker, report_date=day, date_status=status)


@pytest.fixture
def store(lake):
    store = CalendarStore(lake)
    store.upsert_earnings(
        [
            EarningsEventRow(ticker=t, period_end=Q3, report_date=day)
            for t, day in [
                ("A.US", date(2026, 10, 20)),
                ("B.US", date(2026, 10, 21)),
                ("C.US", date(2026, 10, 22)),
                ("D.US", date(2026, 10, 23)),
                ("OLD.US", date(2026, 9, 25)),
            ]
        ],
        source="fake",
        known_at=T1,
    )
    return store


def _statuses(store):
    return {e.ticker: e.date_status for e in store.earnings(date(2026, 9, 1), END)}


def _update(source, store, tickers=("A.US", "B.US", "C.US", "D.US", "OLD.US"), **kw):
    return update_date_status(source, store, list(tickers), TODAY, END, CalendarsSettings(**kw))


def test_a_second_source_marks_the_next_report_dates(store):
    source = Dates(
        {
            "A.US": _says("A.US", date(2026, 10, 20), "confirmed"),
            "B.US": _says("B.US", date(2026, 10, 28), "estimated"),
            "C.US": _says("C.US", date(2026, 10, 29), "confirmed"),
        }
    )
    assert _update(source, store) == DateStatusReport(asked=4, marked=2, failed=0)
    # C: both sources name a day and they differ, so neither is confirmed
    assert _statuses(store) == {
        "A.US": "confirmed",
        "B.US": "estimated",
        "C.US": None,
        "D.US": None,
        "OLD.US": None,
    }
    assert source.asked == ["A.US", "B.US", "C.US", "D.US"]  # soonest first, none in the past
    days = {e.ticker: e.report_date for e in store.earnings(TODAY, END)}
    assert days["B.US"] == date(2026, 10, 21)  # the date itself never moves


def test_another_quarter_says_nothing_about_this_one(store):
    source = Dates({"A.US": _says("A.US", date(2027, 1, 21), "estimated")})
    assert _update(source, store, ["A.US"]).marked == 0
    assert _statuses(store)["A.US"] is None


def test_the_answer_survives_a_refresh_until_the_date_moves(store, lake):
    store.mark_date_status(
        [_says("A.US", date(2026, 10, 20), "confirmed")], TODAY, known_at=T1.replace(hour=7)
    )

    def refresh(day, at):
        row = EarningsEventRow(ticker="A.US", period_end=Q3, report_date=day)
        store.upsert_earnings([row], source="fake", known_at=at)

    refresh(date(2026, 10, 20), T2)
    assert _statuses(store)["A.US"] == "confirmed"
    count = "SELECT COUNT(*) AS n FROM earnings_calendar_versions WHERE ticker = 'A.US'"
    assert lake.sql(count).n[0] == 2  # first seen, then confirmed: the refresh added none
    before = lake.get_earnings_calendar_as_of(T1, ["A.US"])
    assert before["date_status"].isna().all()  # P12: not known yet
    refresh(date(2026, 10, 27), T2.replace(hour=9))
    assert _statuses(store)["A.US"] is None


def test_a_source_that_is_down_is_left_alone_after_a_few_failures(store):
    down = DataSourceError("no answer")
    source = Dates({"A.US": down, "B.US": down, "C.US": down})
    report = _update(source, store, date_status_failures=2)
    assert (report.asked, report.failed) == (2, 2)
    unsupported = Dates({"A.US": UnsupportedCapabilityError("no")})
    assert _update(unsupported, store) == DateStatusReport()


def test_the_requests_are_capped(store):
    source = Dates({})
    _update(source, store, date_status_tickers=2)
    assert source.asked == ["A.US", "B.US"]
