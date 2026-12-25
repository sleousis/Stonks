"""Decision days of a calendar rhythm (REQ-LEAD-DRAW-1, REQ-LEAD-DRAW-2)."""

from __future__ import annotations

from datetime import date
from itertools import islice

import pytest

from stonks.features.rhythm import RHYTHMS, decision_days, is_decision_day


def _first(day: date, rhythm, n: int) -> list[date]:
    return list(islice(decision_days(day, rhythm), n))


def test_quarterly_days_are_the_last_sessions_of_the_quarters_newest_first():
    # 29 March 2024 was Good Friday, 30 and 31 December 2023 a weekend
    assert _first(date(2024, 5, 14), "quarterly", 3) == [
        date(2024, 3, 28),
        date(2023, 12, 29),
        date(2023, 9, 29),
    ]


def test_a_day_that_ends_its_period_is_its_own_first_decision_day():
    assert _first(date(2024, 3, 28), "quarterly", 1) == [date(2024, 3, 28)]
    assert _first(date(2024, 3, 27), "quarterly", 1) == [date(2023, 12, 29)]


def test_monthly_and_yearly():
    assert _first(date(2024, 3, 1), "monthly", 2) == [date(2024, 2, 29), date(2024, 1, 31)]
    assert _first(date(2024, 3, 1), "yearly", 2) == [date(2023, 12, 29), date(2022, 12, 30)]


def test_weekly_uses_thursday_when_friday_is_a_holiday():
    assert _first(date(2024, 4, 3), "weekly", 2) == [date(2024, 3, 28), date(2024, 3, 22)]
    assert is_decision_day(date(2024, 3, 28), "weekly")
    assert not is_decision_day(date(2024, 3, 27), "weekly")


def test_daily_is_the_day_itself_then_the_sessions_before_it():
    assert _first(date(2024, 4, 1), "daily", 3) == [
        date(2024, 4, 1),
        date(2024, 3, 28),
        date(2024, 3, 27),
    ]
    # a coin decides on a Sunday too
    assert is_decision_day(date(2024, 3, 31), "daily")


def test_every_rhythm_gives_days_that_only_go_back():
    for rhythm in RHYTHMS:
        days = _first(date(2024, 7, 17), rhythm, 12)
        assert days == sorted(set(days), reverse=True)
        assert days[0] <= date(2024, 7, 17)


def test_an_unknown_rhythm_is_refused():
    with pytest.raises(ValueError, match="rhythm"):
        next(decision_days(date(2024, 1, 2), "hourly"))  # type: ignore[arg-type]
