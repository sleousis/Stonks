"""A plan's money on a broker portfolio (REQ-LEAD-CASH-3, REQ-LEAD-CASH-4)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.portfolio.plan_cash import (
    DEFAULT_MISSED_CHOICE,
    RETRY_TRADING_DAYS,
    SHORT_CASH_WARNING_DAYS,
    plan_spend,
    short_cash_step,
    short_cash_warning_day,
)

# ---- CASH-3: settled free cash only -----------------------------------------------------


def test_spends_the_amount_plus_its_carry_when_settled_cash_covers_it():
    spend = plan_spend(200.0, carry=15.5, settled_free_cash=1_000.0)
    assert spend.money == pytest.approx(215.5)
    assert spend.short_by == 0.0 and not spend.short


def test_never_spends_more_than_the_settled_free_cash():
    spend = plan_spend(200.0, carry=10.0, settled_free_cash=120.0)
    assert spend.money == pytest.approx(120.0)
    assert spend.short_by == pytest.approx(90.0) and spend.short


def test_never_borrows_with_no_or_negative_cash():
    for cash in (0.0, -500.0, None):
        spend = plan_spend(200.0, carry=0.0, settled_free_cash=cash)
        assert spend.money == 0.0
        assert spend.short_by == pytest.approx(200.0)


def test_other_money_in_the_account_is_never_the_plans():
    # a large balance does not let a date spend past its own amount and carry
    assert plan_spend(200.0, carry=0.0, settled_free_cash=50_000.0).money == pytest.approx(200.0)


@pytest.mark.parametrize("bad", [-1.0, float("nan"), float("inf")])
def test_a_strange_amount_is_refused(bad: float):
    with pytest.raises(ValueError):
        plan_spend(bad, carry=0.0, settled_free_cash=100.0)
    with pytest.raises(ValueError):
        plan_spend(100.0, carry=bad, settled_free_cash=100.0)


def test_unreadable_cash_counts_as_none():
    assert plan_spend(100.0, carry=0.0, settled_free_cash=float("nan")).money == 0.0


# ---- CASH-4: warn, retry five trading days, then missed ---------------------------------


def test_the_warning_goes_out_three_business_days_ahead():
    assert SHORT_CASH_WARNING_DAYS == 3
    assert short_cash_warning_day(date(2026, 3, 16)) == date(2026, 3, 11)  # Mon -> Wed
    assert short_cash_warning_day(date(2026, 3, 19)) == date(2026, 3, 16)  # Thu -> Mon


def test_enough_cash_buys_on_the_date_or_on_a_retry():
    assert short_cash_step(cash_ok=True, trading_days_after=0) == "buy"
    assert short_cash_step(cash_ok=True, trading_days_after=3) == "buy"


def test_short_cash_retries_on_each_of_five_trading_days_then_is_missed():
    assert RETRY_TRADING_DAYS == 5
    assert short_cash_step(cash_ok=False, trading_days_after=0) == "retry"
    for n in range(1, 5):
        assert short_cash_step(cash_ok=False, trading_days_after=n) == "retry"
    assert short_cash_step(cash_ok=False, trading_days_after=5) == "missed"
    assert short_cash_step(cash_ok=False, trading_days_after=9) == "missed"
    # cash that arrives after the last retry no longer buys by itself
    assert short_cash_step(cash_ok=True, trading_days_after=6) == "missed"


def test_a_missed_date_defaults_to_skip():
    assert DEFAULT_MISSED_CHOICE == "skip"


def test_a_negative_day_count_is_refused():
    with pytest.raises(ValueError):
        short_cash_step(cash_ok=False, trading_days_after=-1)
