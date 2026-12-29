"""Why the value changed (REQ-PORT-PNL-22). Every cause is planted on its own
and has to come back in its own part, never in what is left over."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from stonks.insights.value_change import (
    CashMove,
    Line,
    Snapshot,
    SplitEvent,
    TradeEvent,
    explain_change,
)

D0, D1, D2, D3 = (date(2026, 3, d) for d in (2, 3, 4, 5))


def snap(day: date, cash: float, **lines: Line) -> Snapshot:
    held = sum(x.quantity * (x.price or 0.0) * (x.rate or 0.0) for x in lines.values())
    return Snapshot(day, cash, cash + held, lines)


def row(result, symbol):
    return next(h for h in result.holdings if h.symbol == symbol)


def nothing_left(result) -> None:
    assert result.unexplained.shares == pytest.approx(0.0, abs=1e-9)
    assert result.unexplained.cash == pytest.approx(0.0, abs=1e-9)
    assert result.unexplained.prices == pytest.approx(0.0, abs=1e-9)
    assert result.parts.total == pytest.approx(result.change)


def test_a_price_move_is_price():
    r = explain_change(snap(D0, 50, A=Line(10, 100, 1)), snap(D3, 50, A=Line(10, 110, 1)))
    assert r.change == pytest.approx(100)
    assert r.parts.price == pytest.approx(100)
    assert row(r, "A").parts.price == pytest.approx(100)
    nothing_left(r)


def test_a_currency_move_is_currency_and_the_price_part_uses_the_first_rate():
    r = explain_change(snap(D0, 0, A=Line(10, 100, 0.9)), snap(D3, 0, A=Line(10, 110, 0.8)))
    assert r.parts.price == pytest.approx(10 * 10 * 0.9)
    assert r.parts.currency == pytest.approx(10 * 110 * -0.1)
    nothing_left(r)


def test_what_a_new_purchase_made_is_trades_and_the_money_spent_is_no_loss():
    end = snap(D3, 500, A=Line(5, 104, 1))
    r = explain_change(snap(D0, 1000), end, trades=[TradeEvent("A", D1, 5, 100, 1)])
    assert r.parts.trades == pytest.approx(20)
    assert r.parts.price == 0
    nothing_left(r)


def test_a_sale_ends_the_price_move_at_the_price_it_sold_for():
    """No price of the end day is needed for shares nobody holds any more."""
    start = snap(D0, 0, A=Line(10, 100, 1))
    r = explain_change(start, snap(D3, 1080), trades=[TradeEvent("A", D1, -10, 108, 1)])
    assert r.parts.price == pytest.approx(80)
    assert r.parts.trades == 0
    nothing_left(r)


def test_bought_and_sold_inside_the_period():
    trades = [TradeEvent("A", D1, 10, 50, 1), TradeEvent("A", D2, -10, 53, 1)]
    r = explain_change(snap(D0, 1000), snap(D3, 1030), trades=trades)
    assert row(r, "A").parts.trades == pytest.approx(30)
    nothing_left(r)


def test_fees_financing_and_slippage_are_costs():
    start = snap(D0, 1000)
    end = snap(D3, 1000 - 505 - 2 - 3, A=Line(5, 104, 1))
    r = explain_change(
        start,
        end,
        trades=[TradeEvent("A", D1, 5, 101, 1, fee=2, arrival=100)],
        cash=[CashMove("cost", -3, "A")],
    )
    assert r.costs.fees == pytest.approx(-2)
    assert r.costs.slippage == pytest.approx(-5)
    assert r.costs.other == pytest.approx(-3)
    assert r.parts.costs == pytest.approx(-10)
    # the trade itself is measured from the price before slippage
    assert r.parts.trades == pytest.approx(20)
    nothing_left(r)


def test_a_dividend_and_interest_have_their_own_parts():
    start, end = snap(D0, 0, A=Line(10, 100, 1)), snap(D3, 7, A=Line(10, 99, 1))
    r = explain_change(start, end, cash=[CashMove("dividend", 5, "A"), CashMove("cash", 2)])
    assert row(r, "A").parts.dividends == pytest.approx(5)
    assert r.account.cash == pytest.approx(2)
    assert r.parts.price == pytest.approx(-10)
    nothing_left(r)


def test_a_deposit_is_never_a_gain():
    r = explain_change(snap(D0, 100), snap(D3, 1100), cash=[CashMove("deposit", 1000)])
    assert r.parts.deposits == pytest.approx(1000)
    assert r.gain == pytest.approx(0)
    nothing_left(r)


def test_a_short_position_gains_when_the_price_falls():
    end = snap(D3, 1000, A=Line(-10, 90, 1))
    r = explain_change(snap(D0, 0), end, trades=[TradeEvent("A", D1, -10, 100, 1)])
    assert r.parts.trades == pytest.approx(100)
    nothing_left(r)


def test_a_trade_that_flips_a_long_into_a_short():
    start, end = snap(D0, 0, A=Line(10, 100, 1)), snap(D3, 1650, A=Line(-5, 120, 1))
    r = explain_change(start, end, trades=[TradeEvent("A", D1, -15, 110, 1)])
    assert r.parts.price == pytest.approx(100)
    assert r.parts.trades == pytest.approx(-50)
    nothing_left(r)


def test_a_split_is_no_gain_and_scales_earlier_trades():
    start = snap(D0, 1000, A=Line(10, 100, 1))
    end = snap(D3, 500, A=Line(30, 51, 1))
    r = explain_change(
        start,
        end,
        trades=[TradeEvent("A", D1, 5, 100, 1)],
        splits=[SplitEvent("A", D2, D2, 2.0)],
    )
    assert r.parts.price == pytest.approx(20)
    assert r.parts.trades == pytest.approx(10)
    nothing_left(r)


def test_a_split_booked_after_the_end_is_named_as_left_over_not_as_a_loss():
    """The last snapshot still has the old share count at the new price. That
    value is wrong, so the difference is left over and not a price fall."""
    start, end = snap(D0, 0, A=Line(10, 100, 1)), snap(D2, 0, A=Line(10, 50, 1))
    r = explain_change(start, end, splits=[SplitEvent("A", D2, D3, 2.0)])
    assert r.parts.price == pytest.approx(0)
    assert r.unexplained.prices == pytest.approx(-500)
    assert r.parts.total == pytest.approx(r.change) == pytest.approx(-500)


def test_a_split_booked_after_the_start_gives_the_value_back_as_left_over():
    start, end = snap(D1, 0, A=Line(10, 50, 1)), snap(D3, 0, A=Line(20, 50, 1))
    r = explain_change(start, end, splits=[SplitEvent("A", D1, D2, 2.0)])
    assert r.parts.price == pytest.approx(0)
    assert r.unexplained.prices == pytest.approx(500)
    assert r.unexplained.shares == pytest.approx(0)


def test_a_missing_trade_shows_as_shares_and_cash_that_nearly_cancel():
    r = explain_change(snap(D0, 1000), snap(D3, 500, A=Line(5, 104, 1)))
    assert r.unexplained.shares == pytest.approx(520)
    assert r.unexplained.cash == pytest.approx(-500)
    assert r.parts.unexplained == pytest.approx(20)
    assert row(r, "A").parts.unexplained == pytest.approx(520)
    assert r.parts.total == pytest.approx(r.change)


def test_a_missing_fee_is_left_over_cash():
    start = snap(D0, 1000, A=Line(1, 10, 1))
    r = explain_change(start, snap(D3, 993, A=Line(1, 10, 1)))
    assert r.unexplained.cash == pytest.approx(-7)
    assert r.account.unexplained == pytest.approx(-7)


def test_a_late_price_is_left_over_value():
    end = replace(snap(D3, 0, A=Line(10, 110, 1)), total=1080.0)
    r = explain_change(snap(D0, 0, A=Line(10, 100, 1)), end)
    assert r.parts.price == pytest.approx(100)
    assert r.unexplained.prices == pytest.approx(-20)


def test_a_holding_without_a_price_is_named_and_never_split():
    start = snap(D0, 1000, A=Line(10, 100, 1))
    end = Snapshot(D3, 500, 500 + 1100 + 530, {"A": Line(10, 110, 1), "OPT": Line(5, None, 1)})
    r = explain_change(start, end, trades=[TradeEvent("OPT", D1, 5, 100, 1, fee=0)])
    assert r.unpriced == ("OPT",)
    assert row(r, "OPT").parts.total == 0
    # the 500 it cost is not read as missing cash: only its gain is left over
    assert r.unexplained.cash == pytest.approx(0)
    assert r.unexplained.prices == pytest.approx(30)
    assert r.parts.total == pytest.approx(r.change)


def test_rows_are_ordered_by_size_and_add_up():
    start = snap(D0, 0, A=Line(1, 100, 1), B=Line(1, 100, 1), C=Line(1, 100, 1))
    end = snap(D3, 0, A=Line(1, 101, 1), B=Line(1, 60, 1), C=Line(1, 120, 1))
    r = explain_change(start, end)
    assert [h.symbol for h in r.holdings] == ["B", "C", "A"]
    assert sum(h.parts.total for h in r.holdings) + r.account.total == pytest.approx(r.change)
