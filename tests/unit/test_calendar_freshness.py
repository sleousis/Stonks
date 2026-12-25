"""When the calendars count as stale (REQ-UNIV-CAL-21): the 06:00 UTC
refresh has not stored events for over 26 hours."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.calendars.freshness import STALE_AFTER, is_stale

NOW = datetime(2026, 12, 15, 9, 0, tzinfo=UTC)


def test_never_refreshed_is_stale():
    assert is_stale(None, NOW)


def test_the_bound_is_26_hours():
    assert timedelta(hours=26) == STALE_AFTER
    assert not is_stale(NOW - timedelta(hours=26), NOW)
    assert is_stale(NOW - timedelta(hours=26, seconds=1), NOW)


def test_a_morning_refresh_is_fresh_until_the_next_one_is_missed():
    today = datetime(2026, 12, 15, 6, 5, tzinfo=UTC)
    assert not is_stale(today, NOW)
    # tomorrow's 06:00 run failed: still fresh at 08:00, stale after 08:05
    assert not is_stale(today, today + timedelta(hours=26))
    assert is_stale(today, today + timedelta(hours=26, minutes=1))


def test_a_naive_stamp_reads_as_utc():
    assert not is_stale(datetime(2026, 12, 15, 6, 5), NOW)
