"""CalendarStore: idempotent upserts and range reads of the event
calendars (Lake migration 020), plus news reads."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd

from stonks.calendars.store import CalendarStore
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow, EconomicEventRow


def _earn(ticker: str, period: date, report: date, **kw) -> EarningsEventRow:
    return EarningsEventRow(ticker=ticker, period_end=period, report_date=report, **kw)


def test_migration_creates_calendar_tables(lake):
    tables = set(lake.tables())
    assert {"earnings_calendar", "dividend_calendar", "economic_events"} <= tables
    assert {"earnings_calendar_versions", "dividend_calendar_versions"} <= tables


def test_earnings_upsert_is_idempotent_and_moves_report_date(lake):
    store = CalendarStore(lake)
    rows = [
        _earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 29), before_after_market="after"),
        _earn("MSFT.US", date(2026, 9, 30), date(2026, 10, 27), eps_estimate=3.1),
    ]
    assert store.upsert_earnings(rows, source="fake") == 2
    assert store.upsert_earnings(rows, source="fake") == 2
    # the company moves its date: same period, one row
    store.upsert_earnings(
        [_earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 30), before_after_market="after")],
        source="fake",
    )
    got = store.earnings(date(2026, 10, 1), date(2026, 10, 31))
    assert [(e.ticker, e.report_date) for e in got] == [
        ("MSFT.US", date(2026, 10, 27)),
        ("AAPL.US", date(2026, 10, 30)),
    ]
    assert got[1].before_after_market == "after"
    assert got[0].eps_estimate == 3.1


def test_earnings_filter_by_tickers_and_window(lake):
    store = CalendarStore(lake)
    store.upsert_earnings(
        [
            _earn("A.US", date(2026, 6, 30), date(2026, 7, 20)),
            _earn("B.US", date(2026, 6, 30), date(2026, 7, 22)),
            _earn("A.US", date(2026, 9, 30), date(2026, 10, 20)),
        ],
        source="fake",
    )
    got = store.earnings(date(2026, 7, 1), date(2026, 7, 31), tickers=["A.US"])
    assert [(e.ticker, e.report_date) for e in got] == [("A.US", date(2026, 7, 20))]
    assert store.earnings(date(2026, 7, 1), date(2026, 7, 31), tickers=[]) == []


def test_dividend_upsert_keeps_amount_when_later_row_has_none(lake):
    store = CalendarStore(lake)
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 11, 28), amount=0.51)],
        source="fake",
    )
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 11, 28))], source="fake"
    )
    got = store.dividends(date(2026, 11, 1), date(2026, 11, 30))
    assert len(got) == 1
    assert got[0].amount == 0.51


def test_dividend_amount_falls_back_to_the_dividends_table(lake):
    store = CalendarStore(lake)
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 11, 28))], source="fake"
    )
    lake.upsert_dividends(
        pd.DataFrame(
            [
                {
                    "ticker": "KO.US",
                    "ex_date": date(2026, 11, 28),
                    "amount": 0.52,
                    "currency": "USD",
                    "pay_date": date(2026, 12, 15),
                    "record_date": None,
                    "declaration_date": None,
                }
            ]
        )
    )
    [event] = store.dividends(date(2026, 11, 1), date(2026, 11, 30))
    assert event.amount == 0.52
    assert event.currency == "USD"
    assert event.pay_date == date(2026, 12, 15)


def test_economic_events_by_country(lake):
    store = CalendarStore(lake)
    t = datetime(2026, 10, 10, 12, 30, tzinfo=UTC)
    rows = [
        EconomicEventRow(country="us", event_time=t, event_type="CPI", comparison="yoy"),
        EconomicEventRow(country="US", event_time=t, event_type="CPI", comparison="mom"),
        EconomicEventRow(country="DE", event_time=t, event_type="ZEW", estimate=10.0),
    ]
    assert store.upsert_economic(rows, source="fake") == 3
    store.upsert_economic(rows, source="fake")
    all_events = store.economic(date(2026, 10, 1), date(2026, 10, 31))
    assert len(all_events) == 3
    us = store.economic(date(2026, 10, 1), date(2026, 10, 31), countries=["US"])
    assert {(e.event_type, e.comparison) for e in us} == {("CPI", "yoy"), ("CPI", "mom")}
    assert us[0].event_time.tzinfo is not None


def _story(lake, ticker: str, title: str, at: datetime) -> None:
    lake.upsert_news(
        pd.DataFrame(
            [
                {
                    "ticker": ticker,
                    "published_at": at,
                    "title": title,
                    "url": None,
                    "source_name": None,
                    "sentiment": None,
                    "tags": [],
                }
            ]
        )
    )


def test_a_busy_company_does_not_push_the_others_out_of_a_read(lake):
    noon = datetime(2026, 9, 21, 12)
    for i in range(6):
        _story(lake, "LOUD.US", f"Loud {i}", noon - timedelta(minutes=i))
    _story(lake, "QUIET.US", "Quiet", noon - timedelta(hours=5))
    store = CalendarStore(lake)
    both = ["LOUD.US", "QUIET.US"]
    assert "Quiet" not in {n.title for n in store.news(both, limit=4)}
    got = store.news(both, limit=4, per_ticker=2)
    assert [n.title for n in got] == ["Loud 0", "Loud 1", "Quiet"]


def test_news_in_each_tickers_own_window(lake):
    """The window is after the first moment and up to the second one."""
    at = datetime(2026, 9, 21, 16, 30)
    for ticker in ("A.LSE", "B.US"):
        _story(lake, ticker, "At the open edge", at - timedelta(hours=24))
        _story(lake, ticker, "Morning", at - timedelta(hours=6))
        _story(lake, ticker, "At the close", at)
        _story(lake, ticker, "Evening", at + timedelta(hours=3))
    store = CalendarStore(lake)
    utc = at.replace(tzinfo=UTC)
    windows = {
        "A.LSE": (utc - timedelta(hours=24), utc),
        "B.US": (utc - timedelta(hours=24), utc + timedelta(hours=4)),
    }
    got = store.news_in(windows, per_ticker=2)
    assert [(n.ticker, n.title) for n in got] == [
        ("B.US", "Evening"),
        ("A.LSE", "At the close"),
        ("B.US", "At the close"),
        ("A.LSE", "Morning"),
    ]
    assert got[0].published_at.tzinfo is not None
    assert store.news_in({}, per_ticker=2) == []


def test_news_and_sentiment_reads(lake):
    lake.upsert_news(
        pd.DataFrame(
            [
                {
                    "ticker": "AAPL.US",
                    "published_at": datetime(2026, 9, 20, 14, 0),
                    "title": "Apple ships",
                    "url": "https://example.com/a",
                    "source_name": "Wire",
                    "content": None,
                    "symbols": ["AAPL.US"],
                    "tags": ["tech"],
                    "sentiment": 0.6,
                    "sentiment_pos": 0.7,
                    "sentiment_neg": 0.1,
                    "sentiment_neu": 0.2,
                },
                {
                    "ticker": "MSFT.US",
                    "published_at": datetime(2026, 9, 21, 9, 0),
                    "title": "Microsoft slips",
                    "url": None,
                    "source_name": None,
                    "content": None,
                    "symbols": [],
                    "tags": [],
                    "sentiment": -0.4,
                    "sentiment_pos": None,
                    "sentiment_neg": None,
                    "sentiment_neu": None,
                },
            ]
        )
    )
    lake.upsert_news_sentiment(
        pd.DataFrame(
            [
                {
                    "ticker": "AAPL.US",
                    "date": date(2026, 9, 20),
                    "sentiment": 0.5,
                    "article_count": 3,
                },
                {
                    "ticker": "AAPL.US",
                    "date": date(2026, 9, 21),
                    "sentiment": 0.2,
                    "article_count": 1,
                },
            ]
        )
    )
    store = CalendarStore(lake)
    news = store.news(["AAPL.US", "MSFT.US"], limit=10)
    assert [n.title for n in news] == ["Microsoft slips", "Apple ships"]
    assert news[1].tags == ["tech"]
    assert news[1].url == "https://example.com/a"
    assert store.news(["AAPL.US"], limit=10, since=date(2026, 9, 21)) == []
    assert store.news([], limit=10) == []
    sentiment = store.sentiment(["AAPL.US"], since=date(2026, 9, 1))
    assert [(s.day, s.sentiment, s.article_count) for s in sentiment] == [
        (date(2026, 9, 20), 0.5, 3),
        (date(2026, 9, 21), 0.2, 1),
    ]


# ---- versions (REQ-UNIV-CAL-4) and estimated dates (REQ-UNIV-CAL-5) ---------------

T1 = datetime(2026, 10, 1, 6, 0)
T2 = datetime(2026, 10, 8, 6, 0)


def test_earnings_versions_keep_what_was_known_on_each_day(lake):
    store = CalendarStore(lake)
    first = _earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 29), eps_estimate=1.0)
    store.upsert_earnings([first], source="fake", known_at=T1)
    # the same numbers again add no version
    store.upsert_earnings([first], source="fake", known_at=T1 + pd.Timedelta(hours=1))
    store.upsert_earnings(
        [_earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 30), eps_estimate=1.2)],
        source="fake",
        known_at=T2,
    )
    assert lake.sql("SELECT COUNT(*) AS n FROM earnings_calendar_versions").n[0] == 2
    before = lake.get_earnings_calendar_as_of(T2 - pd.Timedelta(seconds=1))
    assert list(before["report_date"]) == [date(2026, 10, 29)]
    assert list(before["eps_estimate"]) == [1.0]
    after = lake.get_earnings_calendar_as_of(T2, tickers=["AAPL.US"])
    assert list(after["report_date"]) == [date(2026, 10, 30)]
    assert list(after["eps_estimate"]) == [1.2]
    assert lake.get_earnings_calendar_as_of(T1 - pd.Timedelta(days=1)).empty
    assert lake.get_earnings_calendar_as_of(T2, tickers=[]).empty


def test_dividend_versions_keep_the_merged_row(lake):
    store = CalendarStore(lake)
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 11, 28), amount=0.51)],
        source="fake",
        known_at=T1,
    )
    # a later row without the amount keeps it, and changes only the pay date
    store.upsert_dividends(
        [DividendEventRow(ticker="KO.US", ex_date=date(2026, 11, 28), pay_date=date(2026, 12, 15))],
        source="fake",
        known_at=T2,
    )
    got = lake.sql(
        "SELECT amount, pay_date, known_at FROM dividend_calendar_versions ORDER BY known_at"
    )
    assert list(got["amount"]) == [0.51, 0.51]
    assert pd.isna(got["pay_date"][0])
    assert got["pay_date"][1].date() == date(2026, 12, 15)


def test_a_point_in_time_view_sees_the_calendar_as_known(lake):
    from stonks.store.pit import PointInTimeLake

    store = CalendarStore(lake)
    store.upsert_earnings(
        [_earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 29), eps_estimate=1.0)],
        source="fake",
        known_at=T1,
    )
    store.upsert_earnings(
        [_earn("AAPL.US", date(2026, 9, 30), date(2026, 10, 30), eps_estimate=1.2)],
        source="fake",
        known_at=T2,
    )
    early = PointInTimeLake(lake, datetime(2026, 10, 5)).get_earnings_calendar_as_known()
    assert list(early["report_date"]) == [date(2026, 10, 29)]
    late = PointInTimeLake(lake, datetime(2026, 10, 9)).get_earnings_calendar_as_known(["AAPL.US"])
    assert list(late["eps_estimate"]) == [1.2]


def test_an_earnings_row_says_whether_its_date_is_estimated(lake):
    store = CalendarStore(lake)
    store.upsert_earnings(
        [
            _earn("A.US", date(2026, 9, 30), date(2026, 10, 20), date_status="estimated"),
            _earn("B.US", date(2026, 9, 30), date(2026, 10, 21), date_status="confirmed"),
            _earn("C.US", date(2026, 9, 30), date(2026, 10, 22)),
        ],
        source="fake",
    )
    got = store.earnings(date(2026, 10, 1), date(2026, 10, 31))
    assert [e.date_status for e in got] == ["estimated", "confirmed", None]
    versions = lake.get_earnings_calendar_as_of(datetime.now(UTC).replace(tzinfo=None))
    assert sorted(versions["date_status"].dropna()) == ["confirmed", "estimated"]
