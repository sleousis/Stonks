"""A chain view says how old its quotes are (REQ-ADV-OPTDATA-14)."""

from __future__ import annotations

from datetime import date

from stonks.options.data.freshness import is_stale, trading_days_since

FRI = date(2026, 3, 6)


def test_trading_days_skip_weekends_and_holidays():
    assert trading_days_since(FRI, FRI) == 0
    assert trading_days_since(FRI, date(2026, 3, 8)) == 0  # the weekend
    assert trading_days_since(FRI, date(2026, 3, 9)) == 1
    # Good Friday 2026-04-03 is no session
    assert trading_days_since(date(2026, 4, 2), date(2026, 4, 6)) == 1


def test_stale_after_three_trading_days():
    assert not is_stale(FRI, date(2026, 3, 11))  # Mon, Tue, Wed
    assert is_stale(FRI, date(2026, 3, 12))  # a fourth session
