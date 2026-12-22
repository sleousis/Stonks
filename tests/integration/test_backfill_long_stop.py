"""The first start after the app stood still for two weeks (docs/backfill.md,
"After a long stop"): the bulk top-up brings every series up to date with no
missing day and one adjustment basis. A fake vendor that adjusts as of the
day of the fetch, no network."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest

from stonks.core.interval import Interval
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.reference_schemas import ExchangeDetailsRow
from stonks.ingest.schemas import RawPriceBar
from stonks.ingest.sources.base import DataSourceError
from stonks.store.reference import ReferenceStore
from tests.integration.test_backfill_runner import Clock, FakeVendor, _run

PHASES = ["symbols", "daily", "daily_topup"]
FIRST = date(2026, 10, 1)
THANKSGIVING = date(2026, 11, 26)
#: What happened to each ticker: ex-date -> what older closes are scaled by.
EVENTS = {
    "AAA.US": {date(2026, 11, 25): 0.99, date(2026, 12, 2): 0.98, date(2026, 12, 8): 0.5},
    "BBB.US": {date(2026, 12, 9): 0.995},
}
TICKERS = ("AAA.US", "BBB.US", "OLD.US", "BTC-USD.CC")


class Market(FakeVendor):
    """Prices with splits and dividends, adjusted as of the day of the
    fetch, on days the market is open (crypto every day)."""

    def __init__(self, clock: Clock) -> None:
        super().__init__()
        self.clock = clock
        self.failing_days: set[date] = set()

    def is_open(self, ticker: str, day: date) -> bool:
        if ticker.endswith(".CC"):
            return True
        return day.weekday() < 5 and day != THANKSGIVING

    def bar(self, ticker: str, day: date) -> RawPriceBar:
        today = self.clock.now.date()
        close = 100.0 + (day - FIRST).days * 0.1
        adj = close
        for ex, factor in EVENTS.get(ticker, {}).items():
            if ex <= day:
                close *= factor
                adj *= factor
            elif ex <= today:
                adj *= factor
        return RawPriceBar(
            ticker=ticker,
            date=day,
            open=close,
            high=close * 1.01,
            low=close * 0.99,
            close=close,
            adj_close=adj,
            volume=1000,
        )

    def history(self, ticker: str) -> dict[date, RawPriceBar]:
        """Every closed session up to yesterday, on today's basis."""
        out = {}
        day = FIRST
        while day < self.clock.now.date():
            if self.is_open(ticker, day):
                out[day] = self.bar(ticker, day)
            day += timedelta(days=1)
        return out

    def fetch_prices(self, ticker, since=None, until=None):
        self._request(f"/eod/{ticker}", 1)
        self._check(ticker)
        return [
            b
            for d, b in self.history(ticker).items()
            if (since is None or d >= since) and (until is None or d <= until)
        ]

    def fetch_bulk_eod(self, exchange: str, day: date) -> list[RawPriceBar]:
        self._request(f"/eod-bulk-last-day/{exchange}", 100)
        if day in self.failing_days:
            raise DataSourceError(f"boom on {day}")
        names = [t for t in TICKERS if t.endswith(f".{exchange}")]
        return [self.bar(t, day) for t in names if self.is_open(t, day)]


@pytest.fixture
def clock() -> Clock:
    c = Clock(datetime(2026, 11, 19, 3, 30, tzinfo=UTC))
    c.slept = []
    return c


@pytest.fixture
def market(clock) -> Market:
    return Market(clock)


def _start(lake, state, market, clock, at: datetime, **kwargs):
    clock.now = at
    return _run(lake, state, market, clock, phases=PHASES, until_budget=True, **kwargs)


def _run_daily(lake, state, market, clock, last: date) -> None:
    """The app up and running: one top-up every morning until ``last``."""
    day = clock.now.date()
    while day <= last:
        report, _, _ = _start(
            lake, state, market, clock, datetime(day.year, day.month, day.day, 3, 30, tzinfo=UTC)
        )
        assert report.stopped in ("finished", "waiting")
        day += timedelta(days=1)


def _differences(lake, market: Market) -> dict[str, list[str]]:
    """Per ticker, the days the lake is missing or holds another
    ``adj_close`` than the vendor's one series of today."""
    out: dict[str, list[str]] = {}
    for ticker in TICKERS:
        frame = lake.get_bars(ticker, Interval.DAY_1, datetime(2026, 1, 1), datetime(2027, 1, 1))
        stored = {
            pd.Timestamp(ts).date(): float(adj)
            for ts, adj in zip(frame["timestamp"], frame["adj_close"], strict=True)
        }
        wrong = []
        for day, bar in market.history(ticker).items():
            if day not in stored:
                wrong.append(f"{day} missing")
            elif stored[day] != pytest.approx(bar.adj_close, rel=1e-4):
                wrong.append(f"{day} {stored[day] / bar.adj_close:.4f}x")
        if wrong:
            out[ticker] = wrong
    return out


def _at(day: date, hour: int = 9) -> datetime:
    return datetime(day.year, day.month, day.day, hour, 0, tzinfo=UTC)


def test_the_first_start_after_a_two_week_stop_catches_up(lake, state, market, clock):
    """Up until Monday 30 Nov, started again on Monday 14 Dec, with a
    dividend and a split in between."""
    _run_daily(lake, state, market, clock, date(2026, 11, 30))
    assert _differences(lake, market) == {}
    market.requests.clear()
    report, bstate, _ = _start(lake, state, market, clock, _at(date(2026, 12, 14)))
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}
    summary = bstate.summary()
    assert summary["daily_topup"].remaining == 0 and summary["daily_topup"].failed == 0
    # ten weekdays missed (30 Nov to 11 Dec) and one overlap day, no
    # history fetched again ticker by ticker
    assert market.requests.count("/eod-bulk-last-day/US") == 11
    assert not [r for r in market.requests if r.startswith("/eod/")]


def test_a_stop_that_began_on_a_holiday_still_sees_the_split(lake, state, market, clock):
    """The last day fetched before the stop had no session, so it has no
    bar to compare the new basis with."""
    _run_daily(lake, state, market, clock, THANKSGIVING + timedelta(days=1))
    _start(lake, state, market, clock, _at(date(2026, 12, 11)))
    assert _differences(lake, market) == {}


def test_a_split_on_the_day_after_a_holiday_rescales_the_series(
    lake, state, market, clock, monkeypatch
):
    monkeypatch.setitem(EVENTS, "BBB.US", {date(2026, 11, 27): 0.5})
    _run_daily(lake, state, market, clock, date(2026, 12, 1))
    assert _differences(lake, market) == {}


def test_a_stop_in_the_middle_of_a_bulk_day_keeps_one_basis(lake, state, market, clock):
    """The app stopped after AAA.US of Monday's bulk day. Two weeks later
    the unit goes on after AAA.US, which must still get the new basis."""
    _run_daily(lake, state, market, clock, date(2026, 11, 30))
    beats: list[str] = []
    settings = BackfillSettings(requests_per_minute=1000, write_chunk_tickers=1)
    report, _, _ = _start(
        lake,
        state,
        market,
        clock,
        _at(date(2026, 12, 1), 3),
        settings=settings,
        heartbeat=beats.append,
        should_stop=lambda: any("US:2026-11-30: 1 of 3" in b for b in beats),
    )
    assert report.stopped == "stopped"
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 15)), settings=settings)
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}


def test_a_day_that_failed_before_the_stop_is_filled_on_one_basis(lake, state, market, clock):
    """A day the vendor could not send stays a hole while later days are
    stored. Filling it two weeks later must not scale a bar twice."""
    market.failing_days = {date(2026, 11, 24)}
    _run_daily(lake, state, market, clock, date(2026, 11, 27))
    market.failing_days = set()
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 11)))
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}


def test_filling_a_hole_leaves_newer_bars_on_the_right_basis(lake, state, market, clock):
    """An older version could store a dividend's new basis behind a hole and
    leave the bars before the hole on the old one. Filling the hole brings
    those along and must not move the bars that were right."""
    market.failing_days = {date(2026, 11, 24)}
    _run_daily(lake, state, market, clock, date(2026, 11, 27))
    market.failing_days = set()
    lake.con.execute(
        """UPDATE bars SET adj_close = adj_close / 0.99
            WHERE ticker = 'AAA.US' AND timestamp < TIMESTAMP '2026-11-24'"""
    )
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 11)))
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}


def test_a_history_fetched_after_the_first_topup_day_keeps_one_basis(lake, state, market, clock):
    """The daily phase takes days, so tickers finish on different ones. The
    first top-up then runs through all those days at once, and each ticker
    needs a bar older than its own first day to see a split."""
    market.failing = {"AAA.US"}
    fill = {"phases": ["symbols", "daily"], "until_budget": True}
    _run(lake, state, market, clock, **fill)
    market.failing = set()
    clock.now = _at(date(2026, 11, 23))
    _run(lake, state, market, clock, **fill)
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 14)))
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}


def test_a_daily_price_job_after_the_stop_leaves_no_hole(lake, market, clock):
    """Without the bulk top-up the daily job keeps the universe's prices. It
    looks back a week, so a stop of two weeks would leave a week missing."""
    tickers = ["AAA.US", "BBB.US"]
    job = IngestPipeline(market, lake, clock=clock)

    def run_job(as_of: date) -> None:
        clock.now = _at(as_of, 22)
        job.run_prices(tickers, since=as_of - timedelta(days=7), until=as_of)

    clock.now = _at(date(2026, 11, 20), 22)
    job.run_prices(tickers)
    run_job(date(2026, 11, 30))
    run_job(date(2026, 12, 14))
    found = _differences(lake, market)
    assert {t: found.get(t) for t in tickers} == {"AAA.US": None, "BBB.US": None}


def test_a_holiday_inside_the_stop_does_not_break_the_chain(lake, state, market, clock):
    """Stopped on Friday 20 Nov, started on 11 Dec: Thanksgiving lies among
    the missed days, and AAA.US went ex-dividend the day before it."""
    market.failing = {"BBB.US"}
    _run_daily(lake, state, market, clock, date(2026, 11, 20))
    market.failing = set()
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 11)))
    assert report.stopped == "finished"
    assert _differences(lake, market) == {}


def test_a_retry_on_another_exchange_does_not_lose_the_overlap(
    lake, state, market, clock, monkeypatch
):
    """The basis moves at midnight while the US days are stored, and right
    then a failed crypto day is tried again."""
    monkeypatch.setitem(EVENTS, "BBB.US", {date(2026, 12, 15): 0.5})
    _run_daily(lake, state, market, clock, date(2026, 11, 30))
    failed: list[date] = []
    inner = market.fetch_bulk_eod

    def flaky(exchange: str, day: date):
        if exchange == "CC" and day == date(2026, 12, 3) and not failed:
            failed.append(day)
            raise DataSourceError("boom")
        if exchange == "US" and day == date(2026, 12, 3):
            clock.now = max(clock.now, datetime(2026, 12, 15, 0, 5, tzinfo=UTC))
        return inner(exchange, day)

    monkeypatch.setattr(market, "fetch_bulk_eod", flaky)
    report, _, _ = _start(lake, state, market, clock, _at(date(2026, 12, 14), 23))
    assert report.stopped == "finished" and failed
    _run_daily(lake, state, market, clock, date(2026, 12, 16))
    assert _differences(lake, market) == {}


def test_weekend_sessions_are_caught_up_too(lake, state, market, clock):
    _run_daily(lake, state, market, clock, date(2026, 11, 30))
    _start(lake, state, market, clock, _at(date(2026, 12, 14)))
    days = {
        d
        for (d,) in lake.con.execute(
            "SELECT CAST(timestamp AS DATE) FROM bars WHERE ticker = 'BTC-USD.CC'"
        ).fetchall()
    }
    assert {date(2026, 12, 5), date(2026, 12, 6)} <= days
    # no bulk call is spent on a weekend the exchange never opens
    keys = {
        r["unit_key"]
        for r in state.sql("SELECT unit_key FROM backfill_units WHERE phase = 'daily_topup'")
    }
    assert "CC:2026-12-05" in keys and "US:2026-12-05" not in keys


def test_a_sunday_market_gets_its_sundays(lake, state, market, clock, monkeypatch):
    """Exchanges that open on Sunday are known by the working days the
    vendor lists for them."""
    monkeypatch.setattr(market, "is_open", lambda ticker, day: True)
    _run_daily(lake, state, market, clock, date(2026, 11, 20))
    ReferenceStore(lake).upsert_exchange_details(
        [ExchangeDetailsRow(exchange="US", working_days=(1, 2, 3, 4, 7))], source="eodhd"
    )
    _run_daily(lake, state, market, clock, date(2026, 11, 24))
    keys = {
        r["unit_key"]
        for r in state.sql("SELECT unit_key FROM backfill_units WHERE exchange = 'US'")
    }
    assert "US:2026-11-22" in keys and "US:2026-11-21" not in keys
