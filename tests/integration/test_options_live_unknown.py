"""A live combo whose send got no answer (REQ-ADV-OPTLIVE-17): its legs are
``unknown``, and no other option order goes out for that underlying until
reconciliation settles it. Other underlyings still trade. A fake IB Gateway
and a real state DB. No network."""

# ruff: noqa: F811 - the fixtures are shared with test_options_live_flow

from __future__ import annotations

import pytest

from stonks.accounts.rules import AccountProfile
from stonks.accounts.rules.profiles import set_profile
from stonks.core.clock import FakeClock
from stonks.core.combos import ComboLeg, ComboOrder
from stonks.core.options import parse_contract_id
from stonks.execution.order_state import current_state, unknown_orders
from stonks.execution.reconcile import reconcile_orders
from stonks.options.live.orders import to_leg_orders
from stonks.production.live.settings import LiveSettings
from stonks.production.submit import submit_tickets
from stonks.production.tickets import decide_tickets, get_ticket, submit_window, write_tickets
from tests.fakes.ib_gateway import AAPL, MSFT, FakeIbGateway, option
from tests.integration.test_options_live_flow import (  # noqa: F401 - fixtures
    ACCOUNT,
    AS_OF,
    IN_WINDOW,
    NOV,
    PID,
    broker_for,
    live_book,
    submit,
)

P190 = option(1013, "AAPL", NOV, "P", 190.0)
P185 = option(1014, "AAPL", NOV, "P", 185.0)
P180 = option(1015, "AAPL", NOV, "P", 180.0)
M400 = option(2013, "MSFT", NOV, "P", 400.0)
M390 = option(2014, "MSFT", NOV, "P", 390.0)


def cid(ticker: str, strike: int) -> str:
    return f"{ticker}:{NOV.isoformat()}:P:{strike}"


@pytest.fixture
def gw() -> FakeIbGateway:
    g = FakeIbGateway([ACCOUNT], contracts=(AAPL, MSFT, P190, P185, P180, M400, M390))
    g.set_values(NetLiquidation="100000", TotalCashValue="60000", AvailableFunds="60000")
    return g


@pytest.fixture(autouse=True)
def us_account(live_book) -> None:
    """No live stage is reached without a profile. A US one needs no key
    information document to buy an option (REQ-LEAD-OPT-4)."""
    set_profile(live_book, AccountProfile(PID, "us"), actor="user:usr_owner")


#: Combos go out in the order of their sold leg's contract id, so ``a1`` (185)
#: is sent before ``a2`` (190), and ``MSFT.US`` last.


def spread(name: str, ticker: str, short: int, long: int) -> ComboOrder:
    return ComboOrder(
        client_id=name,
        legs=(
            ComboLeg("sell", 1, contract=parse_contract_id(cid(ticker, short))),
            ComboLeg("buy", 1, contract=parse_contract_id(cid(ticker, long))),
        ),
        quantity=1.0,
        structure="bull_put_spread",
        net_limit=-1.0,
        effect="open",
    )


def approved(state, combo: ComboOrder) -> list[str]:
    """The combo's approved tickets, due in the window."""
    limits = {leg.instrument: 2.0 for leg in combo.legs}
    tickets = write_tickets(
        state,
        to_leg_orders(combo, {}, limits),
        portfolio_id=PID,
        tick_id=None,
        as_of=AS_OF,
        window=submit_window(AS_OF, LiveSettings().submit),
        hold=lambda o: "options",
        now=IN_WINDOW,
    )
    ids = [t.id for t in tickets]
    decide_tickets(state, ids, approve=True, actor="user:usr_owner", now=IN_WINDOW)
    return ids


def states(state, *combos: str) -> set[str | None]:
    return {current_state(state, f"{c}:{i}") for c in combos for i in (0, 1)}


def sent_refs(gw: FakeIbGateway) -> list[str]:
    return [request.order_ref for _, request in gw.sent]


@pytest.mark.parametrize("fault", ["timeout_after", "disconnect_before"])
def test_a_combo_with_no_answer_is_unknown_and_never_sent_twice(live_book, gw, fault):
    approved(live_book, spread("a1", "AAPL.US", 185, 180))
    gw.submit_fault = fault
    submit(live_book, gw)
    assert states(live_book, "a1") == {"unknown"}
    [reason] = {
        r["status_reason"] for r in live_book.sql("SELECT status_reason FROM orders")
    }  # plain words, no exception text
    assert "did not answer" in reason and "AAPL.US" in reason
    assert "Error" not in reason and "no answer" not in reason
    before = len(gw.sent)
    submit(live_book, gw)
    assert len(gw.sent) == before


def test_the_underlying_waits_and_the_others_trade_in_the_same_run(live_book, gw):
    first = approved(live_book, spread("a1", "AAPL.US", 185, 180))
    second = approved(live_book, spread("a2", "AAPL.US", 190, 185))
    other = approved(live_book, spread("m1", "MSFT.US", 400, 390))
    gw.submit_fault = "timeout_after"
    [pf] = submit(live_book, gw).portfolios
    assert states(live_book, "a1") == {"unknown"}
    assert states(live_book, "a2") == {None}  # never written, never sent
    assert states(live_book, "m1") == {"accepted"}
    assert len(gw.sent) == 2
    assert set(pf.unknown_held) == set(second) and pf.held == 2
    assert (pf.sent, pf.failed) == (2, 2)
    assert {get_ticket(live_book, i).status for i in second} == {"approved"}
    assert {get_ticket(live_book, i).status for i in (*first, *other)} == {"submitted"}


def test_the_held_combo_goes_out_once_reconciliation_settled_the_first(live_book, gw):
    approved(live_book, spread("a1", "AAPL.US", 185, 180))
    approved(live_book, spread("a2", "AAPL.US", 190, 185))
    gw.submit_fault = "timeout_after"  # the gateway did take the order
    submit(live_book, gw)
    assert unknown_orders(live_book, PID) == ("a1:0", "a1:1")
    [pf] = submit(live_book, gw).portfolios  # the gate reconciles first
    assert states(live_book, "a1", "a2") == {"accepted"}, pf
    assert pf.unknown_held == () and len(gw.sent) == 2
    assert len(set(sent_refs(gw))) == 2


def test_a_single_option_order_waits_for_its_underlying_too(live_book, gw):
    """A one-leg order has no combo id and takes the single ticket path."""
    close = ComboOrder(
        client_id="a3",
        legs=(ComboLeg("buy", 1, contract=parse_contract_id(cid("AAPL.US", 180))),),
        quantity=1.0,
        structure="long_put",
        net_limit=2.0,
        effect="open",
    )
    approved(live_book, close)
    approved(live_book, spread("a1", "AAPL.US", 185, 180))
    gw.submit_fault = "timeout_after"  # singles go first: the put gets no answer
    [pf] = submit(live_book, gw).portfolios
    assert current_state(live_book, "a3:0") == "unknown"
    assert states(live_book, "a1") == {None} and len(pf.unknown_held) == 2
    assert len(gw.sent) == 1


def test_a_combo_the_gateway_forgot_stays_unknown_not_rejected(live_book, gw):
    """The order is gone from the gateway's lists but its executions are
    there: "never arrived" would free the underlying and lose a fill."""
    approved(live_book, spread("a1", "AAPL.US", 185, 180))
    gw.submit_fault = "timeout_after"
    submit(live_book, gw)
    gw.fill_combo(sent_refs(gw)[0], 1, [3.0, 2.0])
    gw._trades.clear()
    reconcile_orders(broker_for(live_book, gw), live_book, portfolio_id=PID)
    assert states(live_book, "a1") == {"unknown"}


def test_a_combo_that_never_arrived_frees_the_underlying(live_book, gw):
    approved(live_book, spread("a1", "AAPL.US", 185, 180))
    approved(live_book, spread("a2", "AAPL.US", 190, 185))
    gw.submit_fault = "timeout_after"
    submit(live_book, gw)
    gw._trades.clear()  # IBKR has no trace of it
    submit_tickets(live_book, lambda pid: broker_for(live_book, gw), clock=FakeClock(IN_WINDOW))
    assert states(live_book, "a1") == {"rejected"}
    assert states(live_book, "a2") == {"accepted"}
