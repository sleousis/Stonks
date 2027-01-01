"""A month checked against the broker's own statement (REQ-LEAD-SEAL-7).

Pure comparisons: every fill, fee, dividend and cash flow of a month must
match the statement, or the month says how many items differ."""

from __future__ import annotations

from dataclasses import replace
from datetime import date

import pytest

from stonks.execution.drift import BrokerStatement, StatementCash, StatementExecution
from stonks.production.live.broker_month import (
    LedgerDividend,
    LedgerFill,
    LedgerFlow,
    MonthLedger,
    MonthTolerances,
    can_answer,
    compare_month,
    flow_key,
    month_label,
)

FEB = date(2026, 2, 1)
TOL = MonthTolerances()


def fill(exec_id="e1", *, day=date(2026, 2, 10), qty=10.0, price=100.0, fee=1.0):
    return LedgerFill(
        exec_id=exec_id,
        ticker="AAPL.US",
        quantity=qty,
        price=price,
        fee=fee,
        fee_currency="USD" if fee is not None else None,
        day=day,
    )


def execution(exec_id="e1", *, day=date(2026, 2, 10), qty=10.0, price=100.0, fee=1.0, ref="c1"):
    return StatementExecution(
        exec_id=exec_id,
        quantity=qty,
        symbol="AAPL",
        order_ref=ref,
        trade_date=day,
        cash=-qty * price,
        commission=fee,
        commission_currency="USD",
        currency="USD",
    )


def dividend_paid(amount=2.5, *, day=date(2026, 2, 20), symbol="AAPL"):
    return StatementCash(kind="dividend", amount=amount, date=day, currency="USD", symbol=symbol)


def deposit(amount=5000.0, *, day=date(2026, 2, 3)):
    return StatementCash(kind="deposit", amount=amount, date=day, currency="USD")


def statement(executions=(), cash=(), *, start=date(2026, 1, 1), end=date(2026, 3, 31)):
    return BrokerStatement(
        account_id="U1",
        from_date=start,
        to_date=end,
        executions=tuple(executions),
        cash=tuple(cash),
    )


def ledger(fills=(), dividends=(), flows=()):
    """The order references Stonks wrote are c1 to c3."""
    return MonthLedger(
        fills=tuple(fills),
        dividends=tuple(dividends),
        flows=tuple(flows),
        refs=frozenset({"c1", "c2", "c3"}),
    )


def matching():
    s = statement(
        [execution()],
        [dividend_paid(), deposit()],
    )
    book = ledger(
        [fill()],
        [LedgerDividend(ticker="AAPL.US", ex_date=date(2026, 2, 12), amount=2.5)],
        [LedgerFlow(day=date(2026, 2, 3), amount=5000.0)],
    )
    return s, book


def test_a_month_that_matches_in_full_is_checked():
    s, book = matching()
    out = compare_month(FEB, [s], book, TOL)
    assert out.month == "2026-02"
    assert out.status == "checked" and out.differences == ()
    assert dict(out.compared) == {
        "fills": 1,
        "fees": 1,
        "dividends": 1,
        "cash_flows": 1,
        "unclaimed_flows": 0,
    }
    assert month_label(out) == "Checked against the broker"


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"qty": 9.0}, "fill"),
        ({"price": 101.0}, "fill"),
        ({"fee": 2.0}, "fee"),
    ],
)
def test_a_fill_or_fee_that_differs_is_counted(change, kind):
    s, book = matching()
    book = ledger([fill(**change)], book.dividends, book.flows)
    out = compare_month(FEB, [s], book, TOL)
    assert out.status == "differs"
    assert [d.kind for d in out.differences] == [kind]
    assert month_label(out) == "1 item differs from the broker's statement"


def test_a_fee_not_booked_yet_differs():
    s, book = matching()
    book = ledger([fill(fee=None)], book.dividends, book.flows)
    [d] = compare_month(FEB, [s], book, TOL).differences
    assert (d.kind, d.ours, d.broker) == ("fee", None, 1.0)


def test_executions_missing_on_either_side_differ():
    s = statement([execution("e1"), execution("e2", ref="c2")])
    book = ledger([fill("e1"), fill("e3")])
    out = compare_month(FEB, [s], book, TOL)
    assert sorted((d.kind, d.key) for d in out.differences) == [("fill", "e2"), ("fill", "e3")]
    assert month_label(out) == "2 items differ from the broker's statement"


def test_a_fill_with_no_broker_execution_differs():
    s = statement()
    book = ledger([fill(None)])
    [d] = compare_month(FEB, [s], book, TOL).differences
    assert d.kind == "fill"


def test_dividends_and_cash_flows_that_differ_are_counted():
    s = statement(cash=[dividend_paid(2.0), deposit(4000.0)])
    book = ledger(
        dividends=[LedgerDividend("AAPL.US", date(2026, 2, 12), 2.5)],
        flows=[LedgerFlow(date(2026, 2, 3), 5000.0)],
    )
    out = compare_month(FEB, [s], book, TOL)
    # the 5,000 the statement never listed, and the 4,000 the book never recorded
    assert sorted(d.kind for d in out.differences) == ["cash_flow", "cash_flow", "dividend"]
    dividend = next(d for d in out.differences if d.kind == "dividend")
    assert (dividend.ours, dividend.broker) == (2.5, 2.0)


def test_a_dividend_the_broker_paid_but_the_ledger_never_booked_differs():
    # Stonks bought AAPL in January, so an AAPL dividend is its own
    book = ledger([fill(day=date(2026, 1, 5))], [], [])
    s = statement([execution(day=date(2026, 1, 5))], [dividend_paid()])
    [d] = compare_month(FEB, [s], book, TOL).differences
    assert (d.kind, d.ours, d.broker) == ("dividend", None, 2.5)


def test_a_dividend_paid_the_next_month_still_matches():
    s = statement(cash=[dividend_paid(day=date(2026, 3, 10))])
    book = ledger(dividends=[LedgerDividend("AAPL.US", date(2026, 2, 26), 2.5)])
    assert compare_month(FEB, [s], book, TOL).status == "checked"
    # and March does not count the same payment again
    assert compare_month(date(2026, 3, 1), [s], book, TOL).status == "checked"


def test_a_dividend_not_paid_yet_waits_for_a_later_statement():
    s = statement(end=date(2026, 3, 2))
    book = ledger(dividends=[LedgerDividend("AAPL.US", date(2026, 2, 26), 2.5)])
    out = compare_month(FEB, [s], book, TOL)
    assert (out.status, out.pending, out.differences) == ("waiting", 1, ())
    assert month_label(out) == "Waiting for the broker's statement"


def test_a_month_the_statement_does_not_cover_yet_waits():
    s = statement(end=date(2026, 2, 20))
    out = compare_month(FEB, [s], ledger([fill()]), TOL)
    assert (out.status, out.differences) == ("waiting", ())


def test_a_month_before_every_statement_is_not_checked():
    s = statement(start=date(2026, 3, 1))
    out = compare_month(FEB, [s], ledger([fill()]), TOL)
    assert out.status == "no_statement"
    assert month_label(out) == "Not checked: no broker statement covers this month"


def test_two_statements_that_join_cover_the_month():
    a = statement([execution()], start=date(2026, 1, 1), end=date(2026, 2, 14))
    b = statement([execution()], start=date(2026, 2, 15), end=date(2026, 3, 31))
    out = compare_month(FEB, [a, b], ledger([fill()]), TOL)
    # the same execution in two statements counts once
    assert out.status == "checked" and out.compared["fills"] == 1


def test_the_owners_own_trades_dividends_and_deposits_are_left_out():
    hand = StatementExecution(exec_id="h1", quantity=5.0, symbol="MSFT", trade_date=FEB, cash=-1)
    s = statement([execution(), hand], [dividend_paid(symbol="MSFT"), deposit(), deposit(99.0)])
    book = ledger([fill()], flows=[LedgerFlow(date(2026, 2, 3), 5000.0)])
    key = flow_key(date(2026, 2, 3), 99.0, "USD")
    out = compare_month(FEB, [s], replace(book, not_ours=frozenset({key})), TOL)
    assert out.status == "checked", out.differences
    assert out.compared["dividends"] == 0
    assert out.unclaimed_flows == 1  # the 99 is shown, never hidden


@pytest.mark.parametrize(("amount", "word"), [(99.0, "deposit"), (-99.0, "withdrawal")])
def test_a_deposit_the_portfolio_never_recorded_differs_until_its_owner_answers(amount, word):
    s, book = matching()
    s = replace(s, cash=(*s.cash, deposit(amount), deposit(amount)))
    out = compare_month(FEB, [s], book, TOL)
    assert out.status == "differs" and out.unclaimed_flows == 2
    assert all(can_answer(d) and f"a {word} of 99" in d.detail for d in out.differences)
    first, second = (d.key for d in out.differences)
    assert first != second  # two equal payments need two answers
    one = compare_month(FEB, [s], replace(book, not_ours=frozenset({first})), TOL)
    assert month_label(one) == "1 item differs from the broker's statement"
    both = replace(book, not_ours=frozenset({first, second}))
    assert compare_month(FEB, [s], both, TOL).status == "checked"


def test_only_a_statement_deposit_can_be_somebody_elses():
    s, book = matching()
    late = ledger([fill(price=101.0)], book.dividends, [LedgerFlow(date(2026, 2, 3), 7.0)])
    items = compare_month(FEB, [s], late, TOL).differences
    assert [can_answer(d) for d in items if d.kind == "fill"] == [False]
    assert [d.key for d in items if can_answer(d)] == [flow_key(date(2026, 2, 3), 5000.0, "USD")]


def test_items_of_other_months_are_not_compared():
    s = statement([execution("e9", day=date(2026, 1, 20))])
    book = ledger([fill("e8", day=date(2026, 3, 2))])
    out = compare_month(FEB, [s], book, TOL)
    assert out.status == "checked" and out.compared["fills"] == 0


def test_differences_inside_the_tolerances_match():
    s, book = matching()
    book = ledger(
        [fill(price=100.004, fee=1.005)],
        [LedgerDividend("AAPL.US", date(2026, 2, 12), 2.505)],
        [LedgerFlow(date(2026, 2, 5), 5000.005)],
    )
    assert compare_month(FEB, [s], book, TOL).status == "checked"


def test_a_statement_that_gives_no_price_or_commission_proves_nothing():
    """A month says Checked only when every fill and fee was really compared."""
    for gap, kind in (({"commission": None}, "fee"), ({"cash": None}, "fill")):
        s = statement([replace(execution(), **gap)])
        out = compare_month(FEB, [s], ledger([fill()]), TOL)
        assert (out.status, [d.kind for d in out.differences]) == ("differs", [kind])


def test_an_execution_with_no_trade_date_is_still_compared():
    s = statement([replace(execution(price=101.0), trade_date=None)])
    out = compare_month(FEB, [s], ledger([fill()]), TOL)
    assert (out.status, out.compared["fills"]) == ("differs", 1)
    # booked in February, so March does not look at it
    assert compare_month(date(2026, 3, 1), [s], ledger([fill()]), TOL).status == "checked"
    # never booked at all: no month may say Checked
    lost = statement([replace(execution(), trade_date=None)])
    assert compare_month(FEB, [lost], ledger(), TOL).status == "differs"


def tax(amount=-0.375, *, day=date(2026, 2, 20), symbol="AAPL"):
    return StatementCash(kind="tax", amount=amount, date=day, currency="USD", symbol=symbol)


def test_a_dividend_is_compared_with_what_arrived_after_tax():
    s = statement(cash=[dividend_paid(2.5), tax()])

    def month(booked):
        book = ledger(dividends=[LedgerDividend("AAPL.US", date(2026, 2, 12), booked)])
        return compare_month(FEB, [s], book, TOL)

    assert month(2.125).status == "checked"
    [d] = month(2.5).differences  # credited in full, yet the broker kept the tax
    assert (d.kind, d.ours, d.broker) == ("dividend", 2.5, 2.125)


def test_tax_with_no_dividend_the_ledger_knows_differs():
    s = statement([execution()], [tax()])
    out = compare_month(FEB, [s], ledger([fill()]), TOL)
    assert [(d.kind, d.broker) for d in out.differences] == [("dividend", -0.375)]


def test_a_corrected_dividend_counts_as_its_total():
    rows = [dividend_paid(2.5), dividend_paid(-2.5), dividend_paid(2.6)]
    book = ledger(dividends=[LedgerDividend("AAPL.US", date(2026, 2, 12), 2.6)])
    assert compare_month(FEB, [statement(cash=rows)], book, TOL).status == "checked"


def test_a_dividend_paid_twice_differs_but_one_listed_by_two_statements_does_not():
    book = ledger(dividends=[LedgerDividend("AAPL.US", date(2026, 2, 12), 2.5)])
    twice = statement(cash=[dividend_paid(), dividend_paid()])
    assert compare_month(FEB, [twice], book, TOL).status == "differs"
    once = statement(cash=[dividend_paid()])
    assert compare_month(FEB, [once, once], book, TOL).status == "checked"


def test_a_deposit_recorded_near_a_month_end_is_unclaimed_in_neither_month():
    s = statement(cash=[deposit(day=date(2026, 3, 1))])
    book = ledger(flows=[LedgerFlow(date(2026, 2, 27), 5000.0)])
    for month in (FEB, date(2026, 3, 1)):
        out = compare_month(month, [s], book, TOL)
        assert (out.status, out.unclaimed_flows) == ("checked", 0)
