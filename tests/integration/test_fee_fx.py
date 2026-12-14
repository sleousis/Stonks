"""A commission in another currency keeps its own currency and gets the FX
rate of its day (REQ-EXEC-ORD-7)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from stonks.core.clock import FixedClock
from stonks.execution.brokers.base import Execution
from stonks.execution.fee_fx import stamp_fee_rates
from stonks.execution.reconcile import book_executions
from stonks.fx.rates import FxRates

T0 = datetime(2026, 9, 28, 13, 30, tzinfo=UTC)


def rates(rate: float = 0.9, day: date = date(2026, 9, 25)):
    asked: list[set[str]] = []

    def load(currencies):
        asked.append(set(currencies))
        return FxRates([("USD", "EUR", day, rate)])

    load.asked = asked
    return load


def insert_order(state, client_id="c1"):
    state.execute(
        "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity, order_type,"
        " limit_price, status, broker_order_id, created_at, updated_at, portfolio_id)"
        " VALUES (?, NULL, NULL, 'AAPL.US', 'buy', 10, 'limit', 100, 'pending', NULL, 'x', 'x',"
        " 'pf_default')",
        [client_id],
    )


def execution(commission=1.05, ccy="USD", at=T0):
    return Execution(
        broker_exec_id="e1",
        client_id="c1",
        ticker="AAPL.US",
        side="buy",
        quantity=4.0,
        price=100.0,
        executed_at=at,
        commission=commission,
        commission_currency=ccy,
    )


def fill(state):
    return state.sql("SELECT fee, fee_currency, fee_fx_rate, filled_at FROM fills")[0]


@pytest.fixture
def euro_book(state):
    state.execute("UPDATE portfolios SET base_currency = 'EUR' WHERE id = 'pf_default'")
    insert_order(state)
    return state


def test_a_foreign_commission_keeps_its_currency_and_gets_the_days_rate(euro_book):
    book_executions(euro_book, [execution()], clock=FixedClock(T0))
    assert fill(euro_book)["fee_fx_rate"] is None  # booked without the lake
    assert stamp_fee_rates(euro_book, rates()) == 1
    row = fill(euro_book)
    assert (row["fee"], row["fee_currency"], row["fee_fx_rate"]) == (1.05, "USD", 0.9)


def test_a_commission_in_the_books_currency_is_one_without_a_lookup(euro_book):
    book_executions(euro_book, [execution(ccy="EUR")], clock=FixedClock(T0))
    assert fill(euro_book)["fee_fx_rate"] == 1.0
    load = rates()
    assert stamp_fee_rates(euro_book, load) == 0
    assert load.asked == []


def test_a_stored_rate_is_never_rewritten(euro_book):
    book_executions(euro_book, [execution()], clock=FixedClock(T0))
    stamp_fee_rates(euro_book, rates(0.9))
    assert stamp_fee_rates(euro_book, rates(0.5)) == 0
    assert fill(euro_book)["fee_fx_rate"] == 0.9


def test_a_day_without_a_rate_waits_and_is_never_guessed(euro_book):
    book_executions(euro_book, [execution()], clock=FixedClock(T0))
    # the only rate is from after the fill (P12)
    assert stamp_fee_rates(euro_book, rates(day=date(2026, 9, 30))) == 0
    assert fill(euro_book)["fee_fx_rate"] is None
    assert stamp_fee_rates(euro_book, rates()) == 1


def test_unreadable_rates_leave_the_fill_waiting(euro_book):
    def broken(_currencies):
        raise OSError("the lake is held by another process")

    book_executions(euro_book, [execution()], clock=FixedClock(T0))
    assert stamp_fee_rates(euro_book, broken) == 0
    assert fill(euro_book)["fee_fx_rate"] is None


def test_a_corrected_fee_currency_drops_the_old_rate(euro_book):
    book_executions(euro_book, [execution(ccy="EUR")], clock=FixedClock(T0))
    book_executions(euro_book, [execution(commission=1.2, ccy="USD")], clock=FixedClock(T0))
    row = fill(euro_book)
    assert (row["fee_currency"], row["fee_fx_rate"]) == ("USD", None)


def test_only_the_asked_portfolio_is_stamped(euro_book):
    book_executions(euro_book, [execution()], clock=FixedClock(T0))
    assert stamp_fee_rates(euro_book, rates(), portfolio_id="pf_other") == 0


def test_a_brokers_local_fill_time_is_stored_in_utc(euro_book):
    """REQ-EXEC-ORD-12."""
    new_york = timezone(timedelta(hours=-4))
    at = datetime(2026, 9, 28, 9, 30, tzinfo=new_york)
    book_executions(euro_book, [execution(at=at)], clock=FixedClock(T0))
    assert fill(euro_book)["filled_at"] == "2026-09-28T13:30:00+00:00"
