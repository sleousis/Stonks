"""REQ-DATA-FRESH-4: freshness counts the missed sessions of the ticker's own
exchange, the one rule of `stonks health` and the Data page."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.scheduling.freshness import SessionFreshness


def _at(day: str, hour: int = 12) -> datetime:
    return datetime.fromisoformat(day).replace(hour=hour, tzinfo=UTC)


@pytest.mark.parametrize(
    ("ticker", "last", "now", "missed"),
    [
        # a normal weekend: Friday's price is current all weekend and Monday
        ("AAPL.US", "2026-11-20", _at("2026-11-23"), 0),
        # Tuesday never came: the next update has had its turn
        ("AAPL.US", "2026-11-16", _at("2026-11-18", 12), 0),
        ("AAPL.US", "2026-11-16", _at("2026-11-18", 23), 1),
        # Thanksgiving Thursday has no session, Friday does
        ("AAPL.US", "2026-11-27", _at("2026-11-30"), 0),
        ("AAPL.US", "2026-11-25", _at("2026-11-30"), 1),
        # Chinese Golden Week 2026 is closed from 1 to 7 October
        ("600519.SHG", "2026-09-30", _at("2026-10-07"), 0),
        # Sydney traded on Labor Day, but no update ran on the US holiday
        ("BHP.AU", "2026-09-04", _at("2026-09-08", 10), 0),
        # crypto trades every day, but the update runs after US sessions only
        ("BTC-USD.CC", "2026-11-19", _at("2026-11-22"), 0),
        ("BTC-USD.CC", "2026-11-19", _at("2026-11-24", 3), 3),
    ],
)
def test_missed_sessions_follow_the_tickers_own_calendar(ticker, last, now, missed):
    assert SessionFreshness(now).missed(ticker, date.fromisoformat(last)) == missed


def test_an_exchange_without_a_calendar_has_no_session_count():
    assert SessionFreshness(_at("2026-11-23")).missed("X.NOWHERE", date(2026, 11, 20)) is None
    # calendar days decide there: 4 fresh, 10 stale
    rule = SessionFreshness(_at("2026-11-23"))
    assert rule.label("X.NOWHERE", "1d", date(2026, 11, 19)) == "fresh"
    assert rule.label("X.NOWHERE", "1d", date(2026, 11, 18)) == "stale"
    assert rule.label("X.NOWHERE", "1d", date(2026, 11, 12)) == "old"


def test_the_labels_by_missed_sessions():
    rule = SessionFreshness(_at("2026-11-23"))  # Monday noon, the last counted session is Friday 20
    assert rule.label("AAPL.US", "1d", date(2026, 11, 20)) == "fresh"
    assert rule.label("AAPL.US", "5m", date(2026, 11, 20)) == "fresh"
    assert rule.label("AAPL.US", "1d", date(2026, 11, 19)) == "stale"
    assert rule.label("AAPL.US", "1d", date(2026, 11, 13)) == "stale"  # 5 missed
    assert rule.label("AAPL.US", "1d", date(2026, 11, 12)) == "old"
    # a weekly price stands for the week after it
    assert rule.label("AAPL.US", "1w", date(2026, 11, 13)) == "fresh"
    assert rule.label("AAPL.US", "1w", date(2026, 11, 2)) == "stale"
    assert rule.label("AAPL.US", "1w", date(2026, 10, 1)) == "old"


def test_a_bar_from_today_or_later_is_fresh():
    assert SessionFreshness(_at("2026-11-23")).missed("AAPL.US", date(2026, 11, 24)) == 0


def test_the_cutoffs_agree_with_the_label():
    rule = SessionFreshness(_at("2026-11-30"))
    for code in ("US", "LSE", "CC", "NOWHERE"):
        for interval in ("1d", "1w"):
            fresh, stale = rule.cutoffs(code, interval)
            for day in range(1, 31):
                last = date(2026, 11, day)
                label = "fresh" if last >= fresh else "stale" if last >= stale else "old"
                assert rule.label(f"X.{code}", interval, last) == label
