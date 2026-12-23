"""A ticket that waits while its ticker splits is worked out again in new
shares before it is sent (REQ-LEAD-PLAN-12, P13)."""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from stonks.core.corporate_actions import Split
from stonks.core.types import Order
from stonks.production.live.settings import SubmitSettings
from stonks.production.ticket_splits import rescale_waiting_tickets
from stonks.production.tickets import get_ticket, set_ticket_status, submit_window, write_tickets

DECIDED = date(2027, 1, 11)
NEXT = date(2027, 1, 12)
NOW = datetime(2027, 1, 11, 22, 0, tzinfo=UTC)


def _split(ticker: str = "AAA.US", ratio: float = 4.0, day: date = NEXT) -> Split:
    return Split(ticker=ticker, ex_date=day, ratio=ratio)


@pytest.fixture
def ticket(state):
    state.execute(
        "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
        " VALUES ('pf_1', 'usr_owner', 'Mine', 'broker', '2026-01-01')"
    )

    def write(quantity: float = 10.0, *, hold: bool = False) -> str:
        order = Order(
            client_id=f"c_{quantity}_{hold}",
            ticker="AAA.US",
            side="buy",
            quantity=quantity,
            order_type="limit",
            limit_price=402.0,
            decision_price=400.0,
        )
        [made] = write_tickets(
            state,
            [order],
            portfolio_id="pf_1",
            tick_id=None,
            as_of=DECIDED,
            window=lambda o: submit_window(DECIDED, SubmitSettings(), o.ticker),
            hold=lambda _o: "approve_mode" if hold else None,
            now=NOW,
        )
        return made.id

    return write


@pytest.mark.parametrize("hold", [True, False], ids=["waits for a yes", "approved"])
def test_a_waiting_ticket_counts_in_new_shares_once(state, ticket, hold):
    tid = ticket(hold=hold)
    before = get_ticket(state, tid).status
    for _ in range(2):  # the plan job and the submit job both look
        rescale_waiting_tickets(state, lambda _t: [_split()], NEXT)
    now = get_ticket(state, tid)
    assert (now.quantity, now.status) == (40.0, before)
    row = state.sql("SELECT limit_price FROM order_tickets WHERE id = ?", [tid])[0]
    assert row["limit_price"] == pytest.approx(100.5)  # the same money


def test_a_later_split_and_another_ticker_leave_it_alone(state, ticket):
    tid = ticket()
    later = [_split(day=date(2027, 1, 20)), _split("BBB.US"), _split(day=DECIDED)]
    assert rescale_waiting_tickets(state, lambda _t: later, NEXT) == []
    assert get_ticket(state, tid).quantity == 10.0


def test_a_reverse_split_below_one_share_closes_the_ticket(state, ticket):
    tid = ticket(3.0)
    assert rescale_waiting_tickets(state, lambda _t: [_split(ratio=0.1)], NEXT) == [tid]
    closed = get_ticket(state, tid)
    assert closed.status == "expired" and "less than one share" in (closed.status_reason or "")


def test_a_sent_ticket_and_an_unreadable_lake_change_nothing(state, ticket):
    def busy(_tickers):
        raise OSError("the lake is busy")

    tid = ticket()
    assert rescale_waiting_tickets(state, busy, NEXT) == []
    set_ticket_status(state, tid, "submitted", now=NOW, reason=None)
    assert rescale_waiting_tickets(state, lambda _t: [_split()], NEXT) == []
    assert get_ticket(state, tid).quantity == 10.0
