"""A chart's freshness on the ticker's own exchange: the last closed
session, whether the newest bar is older than it (REQ-UNIV-MKT-8), and the
previous close a day change runs from while a session is still open
(REQ-UX-DATA-4)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.app.chart_freshness import chart_freshness

# Tuesday 15 December 2026, 12:00 UTC: New York has not opened yet.
MORNING = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
# The same Tuesday at 16:00 UTC: New York is open.
MIDDAY = datetime(2026, 12, 15, 16, 0, tzinfo=UTC)


def test_a_bar_from_the_last_closed_session_is_fresh():
    got = chart_freshness("AAPL.US", "equity", date(2026, 12, 14), MORNING)
    assert got.last_session == date(2026, 12, 14)
    assert got.stale is False
    assert got.day_change_since is None


def test_a_bar_older_than_the_last_closed_session_is_stale():
    got = chart_freshness("AAPL.US", "equity", date(2026, 12, 11), MORNING)
    assert got.last_session == date(2026, 12, 14)
    assert got.stale is True


def test_friday_read_on_monday_morning_is_fresh():
    monday = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
    got = chart_freshness("AAPL.US", "equity", date(2026, 12, 11), monday)
    assert got.last_session == date(2026, 12, 11) and got.stale is False


def test_a_bar_of_a_session_still_open_runs_from_the_previous_close():
    got = chart_freshness("AAPL.US", "equity", date(2026, 12, 15), MIDDAY)
    assert got.stale is False
    # Monday's New York close, 16:00 local, 21:00 UTC.
    assert got.day_change_since == datetime(2026, 12, 14, 21, 0, tzinfo=UTC)


def test_the_exchange_is_the_tickers_own():
    # London closes at 16:30 local (UTC in December), so by 17:00 UTC on
    # Tuesday its session is closed while New York's is not.
    evening = datetime(2026, 12, 15, 17, 0, tzinfo=UTC)
    london = chart_freshness("VOD.LSE", "equity", date(2026, 12, 15), evening)
    assert london.last_session == date(2026, 12, 15) and london.day_change_since is None
    york = chart_freshness("AAPL.US", "equity", date(2026, 12, 15), evening)
    assert york.last_session == date(2026, 12, 14) and york.day_change_since is not None


def test_a_delisted_name_is_never_stale():
    got = chart_freshness("GONE.US", "equity", date(2020, 1, 3), MORNING, delisted=True)
    assert got.stale is False


def test_no_bars_or_no_calendar_says_nothing():
    assert chart_freshness("AAPL.US", "equity", None, MORNING).stale is False
    unknown = chart_freshness("NOEXCHANGE", None, date(2020, 1, 3), MORNING)
    assert unknown.last_session is None and unknown.stale is False
