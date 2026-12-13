"""What the owner hears about an option order (REQ-ADV-OPTLIVE-18): one
notice per order and step, stamped PAPER or LIVE, with a link to the ticket.
Simulated fills on the fake gateway only."""

from __future__ import annotations

from datetime import timedelta

import pytest

from stonks.core.clock import FakeClock
from stonks.execution.brokers.base import OrderRejectedError
from stonks.options.live.approval import set_approval
from stonks.options.live.expiry import weekday_sessions
from stonks.options.live.notices import option_ticket_notices, tell_events
from stonks.options.live.run import run_options_live
from stonks.production.submit import submit_tickets
from stonks.production.tickets import decide_tickets, list_tickets, sync_submitted
from tests.integration.test_options_live_flow import (
    AS_OF,
    IN_WINDOW,
    ON,
    P190,
    PID,
    PUT_190,
    broker_for,
    gw,
    live_book,
    run,
)

__all__ = ["gw", "live_book"]

ROLL = ON.model_copy(
    update={
        "expiry": ON.expiry.model_copy(update={"action": "roll"}),
        "max_loss_per_group": 1.0,
        "max_loss_total": 1.0,
    }
)


def outbox(state) -> list[tuple[str, str, str]]:
    rows = state.sql("SELECT title, deep_link, urgency FROM notification_outbox ORDER BY id")
    return [(r["title"], r["deep_link"], r["urgency"]) for r in rows]


def approve(state):
    ids = [t.id for t in list_tickets(state)]
    return decide_tickets(state, ids, approve=True, actor="user:usr_owner", now=IN_WINDOW)


def submit(state, gw, *, clock=None, published=None):
    return submit_tickets(
        state,
        lambda pid: broker_for(state, gw),
        clock=clock or FakeClock(IN_WINDOW),
        publish=None if published is None else published.append,
    )


def plan(state, gw, settings=ON):
    """The plan run through the configured router, so titles carry the stamp."""
    return run_options_live(
        state,
        lambda pid: broker_for(state, gw),
        settings=settings,
        as_of=AS_OF,
        sessions_left=weekday_sessions,
        portfolio_ids=[PID],
    )


def test_a_waiting_option_ticket_is_stamped_live_and_linked(live_book, gw):
    gw.set_position(P190, -1)
    plan(live_book, gw)
    [ticket] = list_tickets(live_book)
    assert outbox(live_book) == [
        ("LIVE · Option order waits for you", f"/orders/approvals?ticket={ticket.id}", "normal")
    ]
    plan(live_book, gw)
    assert len(outbox(live_book)) == 1


def test_a_paper_book_says_paper(state, gw):
    set_approval(state, PID, "covered", actor="user:usr_owner", reason="test")
    gw.set_position(P190, -1)
    plan(state, gw)
    assert [title for title, _, _ in outbox(state)] == ["PAPER · Option order waits for you"]


def test_the_legs_of_a_roll_share_one_notice(live_book, gw):
    gw.set_position(P190, -1)
    published: list = []
    run(live_book, gw, settings=ROLL, published=published)
    assert len(list_tickets(live_book)) == 2
    assert [e.title for e in published] == ["Option order waits for you"]


def test_a_broker_rejection_is_a_high_urgency_notice(live_book, gw, monkeypatch):
    gw.set_position(P190, -1)
    run(live_book, gw)
    [ticket] = approve(live_book)

    def refuse(*_args, **_kwargs):
        raise OrderRejectedError("no")

    monkeypatch.setattr("stonks.execution.brokers.ibkr.broker.IbkrBroker.place_order", refuse)
    published: list = []
    assert submit(live_book, gw, published=published).failed == 1
    [notice] = published
    assert (notice.title, notice.urgency) == ("Option order refused", "high")
    assert notice.deep_link == f"/orders/approvals?ticket={ticket.id}" and "AAPL" not in notice.body


def test_a_ticket_nobody_approved_in_time_says_it_expired(live_book, gw):
    gw.set_position(P190, -1)
    run(live_book, gw)
    published: list = []
    submit(live_book, gw, clock=FakeClock(IN_WINDOW + timedelta(hours=1)), published=published)
    assert [(e.title, e.urgency) for e in published] == [("Option order expired", "normal")]


def test_a_fill_is_the_normal_fill_alert_with_the_ticket_link(live_book, gw):
    gw.set_position(P190, -1)
    run(live_book, gw)
    [ticket] = approve(live_book)
    assert submit(live_book, gw).sent == 1
    live_book.execute(
        "UPDATE orders SET status = 'filled', state = 'filled' WHERE client_id = ?",
        [ticket.client_id],
    )
    published: list = []
    with option_ticket_notices(live_book, published.append):
        sync_submitted(live_book, now=IN_WINDOW)
    [notice] = published
    assert (notice.category, notice.dedupe_key) == ("fill", f"fill:{ticket.client_id}")
    assert notice.deep_link == f"/orders/approvals?ticket={ticket.id}" and PUT_190 in notice.body


def test_a_paper_option_fill_sends_nothing(state, gw):
    """NOTIF3: paper fills only show in the daily summary."""
    set_approval(state, PID, "covered", actor="user:usr_owner", reason="test")
    gw.set_position(P190, -1)
    run(state, gw)
    [ticket] = approve(state)
    state.execute("UPDATE order_tickets SET status = 'submitted' WHERE id = ?", [ticket.id])
    published: list = []
    with option_ticket_notices(state, published.append):
        state.execute("UPDATE order_tickets SET status = 'filled' WHERE id = ?", [ticket.id])
    assert published == []


def test_a_rejected_ticket_notifies_even_when_the_block_raises(live_book, gw):
    gw.set_position(P190, -1)
    run(live_book, gw)
    [ticket] = list_tickets(live_book)
    published: list = []
    with pytest.raises(RuntimeError), option_ticket_notices(live_book, published.append):
        decide_tickets(
            live_book,
            [ticket.id],
            approve=False,
            actor="user:usr_owner",
            reason="no",
            now=IN_WINDOW,
        )
        raise RuntimeError("later")
    assert [e.title for e in published] == ["Option order rejected"]


@pytest.mark.parametrize(
    ("kind", "title"),
    [("assignment", "Option assigned"), ("expiry", "Option expired")],
)
def test_each_option_event_gets_its_own_notice(live_book, gw, kind, title):
    gw.option_event(P190, kind, -1, event_id="E1")
    published: list = []
    run(live_book, gw, published=published)
    gw.option_event(P190, kind, -1, event_id="E2")
    run(live_book, gw, published=published)
    assert [e.title for e in published] == [title, title]
    assert len({e.dedupe_key for e in published}) == 2  # a second one the same day is told too
    client_id = published[0].deep_link.removeprefix("/orders/").replace("%3A", ":")
    assert live_book.sql("SELECT 1 FROM orders WHERE client_id = ?", [client_id])


def test_a_failing_channel_never_stops_the_order(live_book, gw):
    gw.set_position(P190, -1)

    def broken(_event):
        raise RuntimeError("down")

    result = run_options_live(
        live_book,
        lambda pid: broker_for(live_book, gw),
        settings=ON,
        as_of=AS_OF,
        sessions_left=weekday_sessions,
        portfolio_ids=[PID],
        publish=broken,
    )
    assert result.portfolios[0].tickets == 1
    tell_events(live_book, PID, [], broken)
