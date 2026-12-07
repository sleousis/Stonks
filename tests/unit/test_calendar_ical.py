"""The iCalendar feed text (REQ-UNIV-CAL-17): RFC 5545 all-day events with
tickers only, escaped and folded, CRLF line ends."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.calendars.ical import feed_text
from stonks.calendars.models import DividendEvent, EarningsEvent

NOW = datetime(2026, 12, 6, 9, 30, tzinfo=UTC)


def _events():
    earnings = [
        EarningsEvent(
            ticker="AAPL.US",
            name="Apple, Inc; the big one",
            period_end=date(2026, 9, 30),
            report_date=date(2026, 12, 10),
            before_after_market="after",
            eps_estimate=1.5,
        )
    ]
    dividends = [DividendEvent(ticker="KO.US", ex_date=date(2026, 12, 12), amount=0.51)]
    return earnings, dividends


def test_feed_is_crlf_rfc5545_with_all_day_events():
    earnings, dividends = _events()
    text = feed_text(earnings, dividends, now=NOW, name="Stonks calendar")
    assert text.startswith("BEGIN:VCALENDAR\r\nVERSION:2.0\r\n")
    assert text.endswith("END:VCALENDAR\r\n")
    assert "\n" not in text.replace("\r\n", "")
    assert "DTSTART;VALUE=DATE:20261210" in text
    assert "DTEND;VALUE=DATE:20261211" in text
    assert "DTSTART;VALUE=DATE:20261212" in text
    assert "DTSTAMP:20261206T093000Z" in text
    assert text.count("BEGIN:VEVENT") == 2


def test_uids_are_stable_so_a_calendar_updates_instead_of_duplicating():
    earnings, dividends = _events()
    first = feed_text(earnings, dividends, now=NOW, name="x")
    moved = earnings[0].model_copy(update={"report_date": date(2026, 12, 11)})
    second = feed_text([moved], dividends, now=NOW, name="x")
    uid = next(ln for ln in first.split("\r\n") if ln.startswith("UID:"))
    assert uid in second


def test_text_is_escaped_and_long_lines_folded():
    earnings, _ = _events()
    text = feed_text(earnings, [], now=NOW, name="x")
    assert r"Apple\, Inc\; the big one" in text
    for line in text.split("\r\n"):
        assert len(line.encode("utf-8")) <= 75


def test_the_feed_never_carries_quantities_or_money_held():
    earnings, dividends = _events()
    text = feed_text(earnings, dividends, now=NOW, name="x")
    unfolded = text.replace("\r\n ", "")
    assert "AAPL.US earnings" in unfolded
    assert "KO.US ex-dividend" in unfolded
    assert "quantity" not in unfolded.lower()
    assert "shares" not in unfolded.lower()
