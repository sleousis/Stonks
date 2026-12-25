"""Trading moments of a suggested order (CHAT-MKT-1, 3, 6, 8, 9) on the
real NYSE calendar: 2026-12-24 is a half day, 2026-12-25 a holiday."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from stonks.production.trading_moments import (
    close_between,
    first_execution,
    market_line,
    session_over,
    session_phase,
    submit_window_opens,
    ticker_calendar,
)
from stonks.scheduling.calendar import CalendarRangeError, get_calendar


@pytest.fixture(scope="module")
def nyse():
    return get_calendar("XNYS")


def test_mkt_1_a_draft_after_the_close_first_executes_at_the_next_open(nyse):
    at = datetime(2026, 12, 15, 22, 0, tzinfo=UTC)  # Tuesday, after the 16:00 close
    f = first_execution(nyse, at, "Europe/Berlin")
    assert f is not None
    assert f.exchange_time == "2026-12-16T09:30"
    assert f.local_time == "15:30 Europe/Berlin"
    assert f.extended_hours is False
    assert f.as_card() == {
        "exchangeTime": "2026-12-16T09:30",
        "localTime": "15:30 Europe/Berlin",
        "extendedHours": False,
    }


def test_mkt_1_no_first_execution_line_while_the_market_is_open(nyse):
    assert first_execution(nyse, datetime(2026, 12, 15, 16, 0, tzinfo=UTC), "UTC") is None


def test_mkt_1_the_local_time_names_its_date_when_it_differs(nyse):
    f = first_execution(nyse, datetime(2026, 12, 15, 22, 0, tzinfo=UTC), "Pacific/Auckland")
    assert f is not None and f.local_time == "2026-12-17 03:30 Pacific/Auckland"


def test_mkt_8_a_draft_on_the_christmas_holiday_states_the_next_session(nyse):
    f = first_execution(nyse, datetime(2026, 12, 25, 15, 0, tzinfo=UTC), "UTC")
    assert f is not None and f.exchange_time == "2026-12-28T09:30"


def test_mkt_6_the_first_and_last_15_minutes_are_the_auction_and_the_close(nyse):
    assert session_phase(nyse, datetime(2026, 12, 15, 14, 35, tzinfo=UTC)) == "opening_auction"
    assert session_phase(nyse, datetime(2026, 12, 15, 17, 0, tzinfo=UTC)) is None
    assert session_phase(nyse, datetime(2026, 12, 15, 20, 50, tzinfo=UTC)) == "close"
    assert session_phase(nyse, datetime(2026, 12, 15, 22, 0, tzinfo=UTC)) is None
    # a half day closes at 13:00 New York: its close phase starts at 12:45
    assert session_phase(nyse, datetime(2026, 12, 24, 17, 50, tzinfo=UTC)) == "close"


def test_mkt_3_a_close_between_draft_and_now_is_found(nyse):
    made = datetime(2026, 12, 15, 18, 0, tzinfo=UTC)
    assert close_between(nyse, made, datetime(2026, 12, 15, 20, 0, tzinfo=UTC)) is None
    crossed = close_between(nyse, made, datetime(2026, 12, 16, 14, 0, tzinfo=UTC))
    assert crossed == datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
    # drafted in the evening, approved before the next open: no close passed
    evening = datetime(2026, 12, 15, 23, 0, tzinfo=UTC)
    assert close_between(nyse, evening, datetime(2026, 12, 16, 14, 0, tzinfo=UTC)) is None


def test_mkt_9_the_submit_window_opens_before_the_next_open(nyse):
    at = datetime(2026, 12, 15, 22, 0, tzinfo=UTC)
    assert submit_window_opens(nyse, at, 20) == datetime(2026, 12, 16, 14, 10, tzinfo=UTC)
    # inside the window or the session: it is open now
    assert submit_window_opens(nyse, datetime(2026, 12, 16, 14, 15, tzinfo=UTC), 20) is None
    assert submit_window_opens(nyse, datetime(2026, 12, 16, 16, 0, tzinfo=UTC), 20) is None


def test_mkt_8_the_turn_line_names_a_holiday_and_the_next_session(nyse):
    line = market_line(nyse, datetime(2026, 12, 25, 15, 0, tzinfo=UTC), "Europe/Berlin")
    assert "exchange holiday" in line
    assert "Monday 2026-12-28" in line and "09:30 (15:30 Europe/Berlin)" in line


def test_mkt_8_the_turn_line_names_a_half_day(nyse):
    line = market_line(nyse, datetime(2026, 12, 24, 15, 0, tzinfo=UTC), "UTC")
    assert "half day" in line and "13:00" in line


def test_mkt_8_a_weekend_is_not_called_a_holiday(nyse):
    line = market_line(nyse, datetime(2026, 12, 19, 15, 0, tzinfo=UTC), "UTC")
    assert "holiday" not in line and "Monday 2026-12-21" in line


def test_mkt_6_the_turn_line_marks_the_opening_auction_and_the_close(nyse):
    auction = market_line(nyse, datetime(2026, 12, 15, 14, 35, tzinfo=UTC), "UTC")
    assert "open now" in auction and "opening auction" in auction
    close = market_line(nyse, datetime(2026, 12, 15, 20, 50, tzinfo=UTC), "UTC")
    assert "Session phase: close" in close
    plain = market_line(nyse, datetime(2026, 12, 15, 17, 0, tzinfo=UTC), "UTC")
    assert "Session phase" not in plain and "half day" not in plain


def test_a_ticker_with_no_calendar_gives_none():
    assert ticker_calendar("NOSUFFIX") is None
    assert ticker_calendar("AAPL.US") is not None


# ---- the session an order was sent for -----------------------------------------------


@pytest.mark.parametrize(
    ("placed", "day_order", "auction_order"),
    [
        # 2026-12-24 is a half day (14:30 to 18:00 UTC), then a holiday and a weekend
        (datetime(2026, 12, 24, 14, 0, tzinfo=UTC), True, True),  # before the open
        (datetime(2026, 12, 24, 14, 30, tzinfo=UTC), True, False),  # missed the auction
        (datetime(2026, 12, 24, 17, 59, tzinfo=UTC), True, False),
        (datetime(2026, 12, 24, 18, 0, tzinfo=UTC), False, False),  # the early close
        (datetime(2026, 12, 25, 12, 0, tzinfo=UTC), False, False),
        (datetime(2026, 12, 28, 13, 0, tzinfo=UTC), False, False),
    ],
)
def test_an_orders_session_is_over_by_the_calendar(nyse, placed, day_order, auction_order):
    monday = datetime(2026, 12, 28, 13, 30, tzinfo=UTC)  # an hour before the open
    assert session_over(nyse, placed, monday, opening_auction=False) is day_order
    assert session_over(nyse, placed, monday, opening_auction=True) is auction_order


def test_a_session_under_way_is_not_over(nyse):
    placed = datetime(2026, 12, 15, 14, 0, tzinfo=UTC)
    during = datetime(2026, 12, 15, 20, 59, tzinfo=UTC)
    after = datetime(2026, 12, 15, 21, 0, tzinfo=UTC)
    assert not session_over(nyse, placed, during, opening_auction=True)
    assert session_over(nyse, placed, after, opening_auction=True)


@pytest.mark.parametrize("opening_auction", [True, False])
def test_a_market_that_never_closes_has_no_auction_to_wait_for(opening_auction):
    always = get_calendar("24/7")
    now = datetime(2026, 12, 26, 13, 30, tzinfo=UTC)  # a Saturday
    yesterday = datetime(2026, 12, 25, 21, 0, tzinfo=UTC)
    today = datetime(2026, 12, 26, 0, 5, tzinfo=UTC)
    assert session_over(always, yesterday, now, opening_auction=opening_auction)
    assert not session_over(always, today, now, opening_auction=opening_auction)


def test_a_day_outside_the_calendar_is_never_guessed(nyse):
    far = datetime(2090, 1, 1, tzinfo=UTC)
    with pytest.raises(CalendarRangeError):
        session_over(nyse, far, far, opening_auction=False)
