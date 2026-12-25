"""When a stored universe's members are out of date (REQ-UNIV-SET-26)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from stonks.app.universes import coverage_days, coverage_of
from stonks.scheduling.calendar import get_calendar
from stonks.universes.staleness import closes_between, universe_staleness

NYSE = get_calendar("XNYS")
# Friday 2026-03-06 after the close (21:00 UTC is after the 16:00 New York close).
FRIDAY_EVENING = datetime(2026, 3, 6, 21, 30, tzinfo=UTC)


def test_a_refresh_after_the_last_close_is_fresh_over_the_weekend():
    monday_morning = datetime(2026, 3, 9, 12, 0, tzinfo=UTC)
    assert not universe_staleness(FRIDAY_EVENING, None, monday_morning, NYSE).stale


def test_one_missed_close_is_still_fresh_two_are_stale():
    monday_night = datetime(2026, 3, 9, 22, 0, tzinfo=UTC)
    tuesday_night = datetime(2026, 3, 10, 22, 0, tzinfo=UTC)
    assert closes_between(NYSE, FRIDAY_EVENING, monday_night) == 1
    assert not universe_staleness(FRIDAY_EVENING, None, monday_night, NYSE).stale
    late = universe_staleness(FRIDAY_EVENING, None, tuesday_night, NYSE)
    assert late.stale and late.reason == "Not refreshed for two market days or more."


def test_holidays_are_not_sessions():
    """Good Friday 2026-04-03 has no NYSE session."""
    thursday = datetime(2026, 4, 2, 21, 0, tzinfo=UTC)
    monday_night = datetime(2026, 4, 6, 21, 0, tzinfo=UTC)
    assert closes_between(NYSE, thursday, monday_night) == 1


def test_a_failed_refresh_is_stale_and_a_never_refreshed_one_is_not():
    failed = universe_staleness(FRIDAY_EVENING, FRIDAY_EVENING, FRIDAY_EVENING, NYSE)
    assert failed.stale and failed.reason == "The last refresh did not finish."
    assert not universe_staleness(None, None, FRIDAY_EVENING, NYSE).stale


def test_months_old_is_stale_without_reading_the_calendar():
    class Exploding:
        def sessions(self, *_):
            raise AssertionError("not read")

    old = datetime(2025, 1, 2, tzinfo=UTC)
    assert universe_staleness(old, None, FRIDAY_EVENING, Exploding()).stale  # type: ignore[arg-type]


def test_without_a_calendar_weekdays_stand_in():
    tuesday_night = datetime(2026, 3, 10, 22, 0, tzinfo=UTC)
    assert closes_between(None, FRIDAY_EVENING, tuesday_night) == 2
    assert universe_staleness(FRIDAY_EVENING, None, tuesday_night).stale


def test_naive_times_count_as_utc():
    naive = datetime(2026, 3, 6, 21, 30)
    assert closes_between(NYSE, naive, datetime(2026, 3, 9, 22, 0)) == 1


def test_the_count_years_are_compared_with_is_todays_also_after_june():
    """REQ-UNIV-SET-20: a list that started in autumn has members today,
    even though it had none on 30 June."""
    today = date(2026, 12, 22)
    assert coverage_days(date(2024, 1, 2), today) == [date(2024, 6, 30), date(2025, 6, 30), today]
    assert coverage_days(None, today) == [today]
    assert coverage_days(date(2026, 9, 1), today) == [today]
    # a history that starts after 30 June has no count for that year
    assert coverage_days(date(2025, 9, 1), today) == [today]
    report = coverage_of("u", {date(2025, 6, 30): 6, today: 10})
    assert report.expected == 10 and report.thin_until == 2025
