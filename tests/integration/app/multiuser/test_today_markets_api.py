"""The markets part of Today over HTTP (REQ-UX-TODAY-12 to 15): scoped to
the caller's own books and lists, honest about what is not stored, and one
of the reads the first screen carries."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.app.first_screen import first_screen_paths
from stonks.core.clock import FixedClock
from stonks.ingest.calendar_schemas import DividendEventRow, EarningsEventRow
from stonks.store.lake import DuckDBLake
from tests.integration.app.multiuser.test_calendars_api import (  # noqa: F401 - fixtures
    app,
    books,
    calendar_source,
    client,
)
from tests.news_rows import news_frame

# ruff: noqa: F811 - the calendar fixtures are imported and requested by name

#: The seeded lake's last bar day, a Wednesday, after the New York close.
DAY = date(2026, 4, 1)
NOW = datetime(2026, 4, 1, 22, tzinfo=UTC)
URL = "/api/today/markets"


@pytest.fixture(autouse=True)
def _that_evening(client):
    client.app.state.services.today_markets.clock = FixedClock(NOW)


def _news(lake: DuckDBLake, ticker: str, title: str, at: datetime, url: str | None) -> None:
    lake.upsert_news(
        news_frame(
            [
                {
                    "ticker": ticker,
                    "published_at": at.replace(tzinfo=None),
                    "title": title,
                    "url": url,
                    "source_name": "Wire",
                }
            ]
        )
    )


@pytest.fixture
def told(settings, books):
    """A jump in UP.US on the last day, its results the evening before, an
    ex-dividend date on FLAT.US, and three headlines."""
    from stonks.calendars.store import CalendarStore

    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "UPDATE bars SET close = close * 1.1, adj_close = adj_close * 1.1"
            " WHERE ticker = 'UP.US' AND CAST(timestamp AS DATE) = ?",
            [DAY],
        )
        store = CalendarStore(lake)
        store.upsert_earnings(
            [
                EarningsEventRow(
                    ticker="UP.US",
                    period_end=date(2026, 2, 28),
                    report_date=DAY - timedelta(days=1),
                    before_after_market="after",
                    surprise_percent=8.0,
                )
            ],
            source="fake",
        )
        store.upsert_dividends(
            [DividendEventRow(ticker="FLAT.US", ex_date=DAY, amount=0.25, currency="USD")],
            source="fake",
        )
        _news(lake, "UP.US", "Up beats", NOW - timedelta(hours=9), "https://news.example/up")
        _news(lake, "UP.US", "Flat and Up", NOW - timedelta(hours=8), "http://news.example/b")
        _news(lake, "FLAT.US", "Flat pays", NOW - timedelta(hours=7), None)


def test_it_starts_from_what_the_person_holds(client, people, told):
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert (body["held"], body["watched"]) == (1, 0)
    (mover,) = body["movers"]
    assert (mover["ticker"], mover["name"], mover["held"]) == ("UP.US", "Up Corp", True)
    assert mover["change_pct"] == pytest.approx(0.1, abs=0.01)
    assert 0 < mover["usual_pct"] < 0.02
    assert (mover["previous_day"], mover["day"]) == ("2026-03-31", "2026-04-01")
    assert [r["kind"] for r in mover["reasons"]] == ["earnings", "news"]
    assert mover["reasons"][0]["surprise_percent"] == 8.0
    assert body["data_as_of"] == "2026-04-01"


def test_a_filing_between_the_two_closes_is_a_dated_fact(client, people, told, settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_corporate_filings(
            pd.DataFrame(
                [
                    {
                        "accession_number": "0000000000-26-000001",
                        "ticker": "UP.US",
                        "issuer_cik": "1",
                        "form": "8-K",
                        "filing_date": DAY,
                        "known_at": NOW.replace(tzinfo=None) - timedelta(hours=9),
                        "period_of_report": DAY,
                        "items": "5.02",
                        "url": "https://www.sec.gov/up",
                        "source": "fake",
                    }
                ]
            )
        )
    got = client.get(URL, headers=people["alice"]["headers"])
    assert got.status_code == 200, got.text
    filing = next(r for r in got.json()["movers"][0]["reasons"] if r["kind"] == "filing")
    assert (filing["at"], filing["url"]) == ("2026-04-01T13:00:00Z", "https://www.sec.gov/up")
    assert filing["items"] and all(isinstance(name, str) for name in filing["items"])


def test_one_broken_part_never_costs_the_page(client, people, told, monkeypatch):
    def broken(*_args, **_kw):
        raise TypeError("a row nobody expected")

    for part in ("move_reasons", "headlines", "index_lines"):
        monkeypatch.setattr(f"stonks.app.today_markets.{part}", broken)
    got = client.get(URL, headers=people["alice"]["headers"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert [(m["ticker"], m["reasons"]) for m in body["movers"]] == [("UP.US", [])]
    assert (body["headlines"], body["indices"]) == ([], [])
    # named as unread, never as something the data does not hold
    assert body["unread"] == ["calendars", "news", "indices"]
    assert body["missing"] == []


def test_prices_that_could_not_be_read_are_not_called_missing(client, people, told, monkeypatch):
    def broken(*_args, **_kw):
        raise OSError("the disk was busy")

    monkeypatch.setattr("stonks.app.today_markets.read_closes", broken)
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert (body["movers"], body["unpriced"], body["unpriced_count"]) == ([], [], 0)
    assert body["unread"] == ["prices", "indices"]
    assert body["missing"] == []
    assert [h["title"] for h in body["headlines"]] == ["Flat and Up", "Up beats"]


def test_a_headline_from_the_future_waits(client, people, told, settings):
    with DuckDBLake(settings.lake.path) as lake:
        _news(lake, "UP.US", "Tomorrow", NOW + timedelta(hours=9), None)
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert [h["title"] for h in body["headlines"]] == ["Flat and Up", "Up beats"]


def test_a_busy_evening_never_costs_a_move_its_facts(client, people, told, settings):
    """Hundreds of stories after the close must not push out the one that was
    out before it, on this name or on another."""
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_news(
            news_frame(
                {
                    "ticker": "UP.US",
                    "published_at": NOW.replace(tzinfo=None) - timedelta(minutes=45, seconds=i),
                    "title": f"Evening note {i}",
                }
                for i in range(400)
            )
        )
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    news = next(r for r in body["movers"][0]["reasons"] if r["kind"] == "news")
    assert news["title"] == "Flat and Up"


def test_a_watchlist_counts_too_and_nobody_sees_another_persons(client, people, told):
    bob = client.get(URL, headers=people["bob"]["headers"]).json()
    assert (bob["held"], bob["watched"]) == (0, 2)
    assert {m["ticker"] for m in bob["movers"]} == {"DOWN.US", "FLAT.US"}
    assert not any(m["held"] for m in bob["movers"])
    flat = next(m for m in bob["movers"] if m["ticker"] == "FLAT.US")
    assert [(r["kind"], r["amount"]) for r in flat["reasons"]] == [
        ("dividend", 0.25),
        ("news", None),
    ]
    assert [h["title"] for h in bob["headlines"]] == ["Flat pays"]
    assert "UP.US" not in client.get(URL, headers=people["bob"]["headers"]).text


def test_headlines_come_newest_first_and_link_only_over_https(client, people, told):
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert body["headlines_about"] == "followed"
    assert [(h["title"], h["url"], h["source_name"]) for h in body["headlines"]] == [
        ("Flat and Up", None, "Wire"),
        ("Up beats", "https://news.example/up", "Wire"),
    ]


def test_the_exchanges_are_the_ones_in_use(client, people, told):
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert body["follows_exchanges"] is True
    (state,) = body["exchanges"]
    assert (state["calendar"], state["instruments"], state["is_open"]) == ("XNYS", 1, False)
    assert state["opens_at"] == "2026-04-02T13:30:00Z"


def test_someone_who_follows_nothing_still_gets_a_page_that_says_what_is_missing(client, people):
    body = client.get(URL, headers=people["vic"]["headers"]).json()
    assert (body["held"], body["watched"], body["movers"]) == (0, 0, [])
    assert body["follows_exchanges"] is False
    assert [s["calendar"] for s in body["exchanges"]] == ["XNYS", "XLON", "XETR"]
    assert body["headlines_about"] == "market"
    assert body["headlines"] == []
    # nobody is told about prices they never asked for
    assert body["missing"] == ["calendars", "news", "indices"]
    assert body["data_as_of"] is None


def test_an_index_fund_stands_in_and_brings_the_market_headlines(client, people, settings):
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO bars SELECT * REPLACE ('SPY.US' AS ticker) FROM bars WHERE ticker = 'UP.US'"
        )
        _news(lake, "SPY.US", "Stocks rise", NOW - timedelta(hours=9), "https://news.example/s")
    body = client.get(URL, headers=people["vic"]["headers"]).json()
    (line,) = body["indices"]
    assert (line["name"], line["ticker"], line["stand_in"]) == ("S&P 500", "SPY.US", True)
    assert len(line["closes"]) == 63
    assert line["as_of"] == body["data_as_of"] == "2026-04-01"
    assert [h["title"] for h in body["headlines"]] == ["Stocks rise"]
    assert body["missing"] == ["calendars"]


def test_a_followed_name_without_a_price_is_named(client, people, books):
    made = client.post(
        "/api/watchlists",
        json={"name": "More", "tickers": ["NOPE.US"]},
        headers=people["alice"]["headers"],
    )
    assert made.status_code == 201, made.text
    body = client.get(URL, headers=people["alice"]["headers"]).json()
    assert body["unpriced"] == ["NOPE.US"] and body["unpriced_count"] == 1
    assert [m["ticker"] for m in body["movers"]] == ["UP.US"]


def test_a_lake_without_news_or_calendar_tables_leaves_only_those_parts_empty(
    client, people, books, settings
):
    with DuckDBLake(settings.lake.path) as lake:
        for table in ("news", "earnings_calendar", "dividend_calendar", "corporate_filings"):
            lake.con.execute(f"DROP TABLE {table}")
    got = client.get(URL, headers=people["alice"]["headers"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert [m["ticker"] for m in body["movers"]] == ["UP.US"]
    assert body["movers"][0]["reasons"] == []
    assert body["missing"] == ["calendars", "news", "indices"]
    assert body["unread"] == []


def test_it_rides_on_the_first_screen_and_needs_a_sign_in(client):
    assert URL in first_screen_paths()
    assert client.get(URL).status_code == 401
