"""A plan's due dates (REQ-LEAD-PLAN-4): weekly, monthly or quarterly from
a first date, the month's last day when the month is shorter, and the next
open day of each ticker's exchange when the day is closed."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.plans.schedule import (
    due_dates,
    next_due,
    open_day,
    trading_days_after,
)
from stonks.scheduling.calendar import get_calendar


def test_monthly_dates_keep_the_first_day_and_clamp_to_the_month_end() -> None:
    days = due_dates(date(2026, 1, 31), "monthly", date(2026, 1, 1), date(2026, 5, 31))
    assert days == [
        date(2026, 1, 31),
        date(2026, 2, 28),  # February has no 31st
        date(2026, 3, 31),  # and the anchor stays the 31st
        date(2026, 4, 30),
        date(2026, 5, 31),
    ]


def test_a_leap_february_ends_on_the_29th() -> None:
    days = due_dates(date(2027, 11, 30), "quarterly", date(2027, 1, 1), date(2028, 6, 1))
    assert days == [date(2027, 11, 30), date(2028, 2, 29), date(2028, 5, 30)]


def test_weekly_dates_step_seven_days_and_start_inside_the_window() -> None:
    days = due_dates(date(2026, 3, 2), "weekly", date(2026, 3, 10), date(2026, 3, 31))
    assert days == [date(2026, 3, 16), date(2026, 3, 23), date(2026, 3, 30)]


def test_no_date_comes_before_the_first() -> None:
    assert due_dates(date(2026, 6, 15), "monthly", date(2026, 1, 1), date(2026, 6, 14)) == []


def test_next_due_is_the_first_date_on_or_after_a_day() -> None:
    assert next_due(date(2026, 1, 31), "monthly", date(2026, 2, 1)) == date(2026, 2, 28)
    assert next_due(date(2026, 1, 31), "monthly", date(2026, 2, 28)) == date(2026, 2, 28)
    assert next_due(date(2026, 3, 15), "monthly", date(2026, 1, 1)) == date(2026, 3, 15)


@pytest.mark.parametrize("cadence", ["daily", "yearly", ""])
def test_an_unknown_cadence_is_refused(cadence: str) -> None:
    with pytest.raises(ValueError):
        due_dates(date(2026, 1, 1), cadence, date(2026, 1, 1), date(2026, 2, 1))  # type: ignore[arg-type]


def test_a_closed_day_moves_to_the_next_open_day_of_that_exchange() -> None:
    nyse = get_calendar("XNYS")
    lse = get_calendar("XLON")
    # Saturday 2026-01-31 -> Monday 2026-02-02 on both
    assert open_day(date(2026, 1, 31), nyse) == date(2026, 2, 2)
    # US Independence Day (observed Friday 2026-07-03): New York is shut, London trades
    assert open_day(date(2026, 7, 3), nyse) == date(2026, 7, 6)
    assert open_day(date(2026, 7, 3), lse) == date(2026, 7, 3)
    # Boxing Day 2026 is a Saturday, so London closes Monday 28 December
    assert open_day(date(2026, 12, 28), lse) == date(2026, 12, 29)
    assert open_day(date(2026, 12, 28), nyse) == date(2026, 12, 28)


def test_trading_days_after_counts_sessions_after_a_day_up_to_another() -> None:
    nyse = get_calendar("XNYS")
    # Mon 2026-03-02 to Mon 2026-03-09: Tue..Fri and Mon = 5 sessions
    assert trading_days_after(nyse, date(2026, 3, 2), date(2026, 3, 9)) == 5
    assert trading_days_after(nyse, date(2026, 3, 2), date(2026, 3, 2)) == 0
    assert trading_days_after(nyse, date(2026, 3, 9), date(2026, 3, 2)) == 0


def test_a_day_past_the_exchange_calendar_stays_that_day() -> None:
    """A calendar knows its holidays about a year ahead. A first date after
    that is shown as it is, and moves once its holidays are known."""
    far = date(2045, 1, 1)
    assert open_day(far, get_calendar("XLON")) == far
    assert open_day(far, get_calendar("XNYS")) == far
