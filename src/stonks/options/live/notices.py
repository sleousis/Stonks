"""What the owner hears about a live option order (REQ-ADV-OPTLIVE-18).

One notice per option order and step, on the owner's own channels: it waits
for approval, filled, was rejected (by a person or the broker), did not
fill, was cancelled, or expired unsent. The legs of a combo go out as one
order, so they share one notice. An assignment, an exercise and an expiry
of the option itself get one notice per event.

- The router stamps every title PAPER or LIVE from the portfolio.
- The link opens the ticket, or for an assignment, an exercise or an expiry
  the ledger order that booked it (no ticket exists for those).
- No ticker, quantity or amount leaves the server. A fill is the exception
  the owner chose: it goes out as the normal fill alert (category ``fill``,
  real money only, NOTIF3), which names the side and the contract.
- Only a broker rejection, an assignment and an exercise are high urgency
  (NOTIF8): the rest waits out quiet hours.

Publishing never raises: the order matters more than its notice.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from stonks.logging import get_logger
from stonks.notify.events import Audience, Category, Event, Urgency
from stonks.options.live.events import BookedEvent
from stonks.production.tickets import (
    OPEN_STATUSES,
    Ticket,
    get_ticket,
    tickets_recorded,
)
from stonks.store.state import SqliteState

_log = get_logger("stonks.options.live.notices")

Publish = Callable[[Event], Any]


@dataclass(frozen=True)
class _Words:
    title: str
    body: str
    category: Category = "order"
    urgency: Urgency = "normal"


#: A ticket's new status, in words. ``filled`` is the fill alert's, and
#: ``approved`` and ``submitted`` are steps on the way that need no notice.
WORDS: dict[str, _Words] = {
    "awaiting_approval": _Words(
        "Option order waits for you", "An option order in {book} waits for your approval."
    ),
    "rejected": _Words("Option order rejected", "An option order in {book} was turned down."),
    "failed": _Words(
        "Option order refused",
        "An option order in {book} was refused and is not working at the broker.",
        category="risk",
        urgency="high",
    ),
    "unfilled": _Words(
        "Option order did not fill", "An option order in {book} ended without a fill."
    ),
    "cancelled": _Words("Option order cancelled", "An option order in {book} was cancelled."),
    "expired": _Words(
        "Option order expired",
        "An option order in {book} was not sent before its deadline. Nothing was traded.",
    ),
}

EVENT_WORDS: dict[str, _Words] = {
    "assignment": _Words(
        "Option assigned",
        "A short option in {book} was assigned.{moved}",
        category="risk",
        urgency="high",
    ),
    "exercise": _Words(
        "Option exercised",
        "A long option in {book} was exercised.{moved}",
        category="risk",
        urgency="high",
    ),
    "expiry": _Words("Option expired", "An option in {book} expired and left the book."),
}


def ticket_link(ticket_id: str) -> str:
    """The Approvals page, opened on one ticket."""
    return f"/orders/approvals?ticket={quote(ticket_id, safe='')}"


def _book_name(state: SqliteState, portfolio_id: str) -> str:
    rows = state.sql("SELECT name FROM portfolios WHERE id = ?", [portfolio_id])
    return str(rows[0]["name"]) if rows else portfolio_id


def _send(state: SqliteState, events: Iterable[Event], publish: Publish | None) -> None:
    from stonks.notify.router import configured_router

    for event in events:
        try:
            (publish or configured_router(state).publish)(event)
        except Exception as exc:
            _log.error("options.notice_failed", portfolio_id=event.portfolio_id, error=str(exc))


def _order_key(ticket: Ticket) -> str:
    """The order a ticket belongs to: its combo, or the ticket alone."""
    combo = (ticket.order.decision_context or {}).get("combo_id")
    return str(combo) if combo else ticket.id


def tell_tickets(
    state: SqliteState, tickets: Sequence[Ticket], publish: Publish | None = None
) -> None:
    """One notice per order of ``tickets`` about the status it has now."""
    try:
        _send(state, _ticket_events(state, tickets), publish)
    except Exception as exc:
        _log.error("options.ticket_notices_failed", error=str(exc))


def _ticket_events(state: SqliteState, tickets: Sequence[Ticket]) -> list[Event]:
    orders: dict[tuple[str, str, str], list[Ticket]] = {}
    for t in tickets:
        orders.setdefault((t.portfolio_id, _order_key(t), t.status), []).append(t)
    out: list[Event] = []
    for (pid, key, status), legs in orders.items():
        first = min(legs, key=lambda t: t.client_id)
        if status == "filled":
            out.extend(_fill_events(state, legs))
            continue
        words = WORDS.get(status)
        if words is None:
            continue
        out.append(
            Event(
                category=words.category,
                level="warning",
                urgency=words.urgency,
                title=words.title,
                body=words.body.format(book=_book_name(state, pid)),
                audience=Audience.owner_of(pid),
                dedupe_key=f"option_ticket:{pid}:{key}:{status}"[:200],
                deep_link=ticket_link(first.id),
                portfolio_id=pid,
            )
        )
    return out


def _fill_events(state: SqliteState, legs: Sequence[Ticket]) -> list[Event]:
    """The normal fill alert of each leg (the router drops one a reconcile
    already sent). Paper fills send nothing (NOTIF3)."""
    from stonks.notify.router import portfolio_is_real_money
    from stonks.production.fill_alerts import fill_event

    pid = legs[0].portfolio_id
    if not portfolio_is_real_money(state, pid):
        return []
    name = _book_name(state, pid)
    return [
        fill_event(
            pid, name, t.client_id, t.side, t.ticker, partial=False, deep_link=ticket_link(t.id)
        )
        for t in legs
    ]


def _open_option_tickets(state: SqliteState) -> dict[str, str]:
    """Option tickets that can still change: id to status."""
    if not tickets_recorded(state):
        return {}
    statuses = sorted({*OPEN_STATUSES, "submitted"})
    marks = ", ".join("?" for _ in statuses)
    rows = state.sql(
        f"SELECT id, status FROM order_tickets WHERE status IN ({marks}) AND ticker LIKE '%:%:%:%'",
        statuses,
    )
    return {str(r["id"]): str(r["status"]) for r in rows}


@contextmanager
def option_ticket_notices(state: SqliteState, publish: Publish | None = None) -> Iterator[None]:
    """Tell the owners about every option ticket whose status changed inside
    the block, also when the block raises (a refused decision can expire
    tickets first)."""
    try:
        before = _open_option_tickets(state)
    except Exception as exc:
        _log.error("options.ticket_notices_failed", error=str(exc))
        before = {}
    try:
        yield
    finally:
        try:
            now = [get_ticket(state, tid) for tid in before]
            tell_tickets(state, [t for t in now if t.status != before[t.id]], publish)
        except Exception as exc:
            _log.error("options.ticket_notices_failed", error=str(exc))


def tell_events(
    state: SqliteState,
    portfolio_id: str,
    booked: Sequence[BookedEvent],
    publish: Publish | None = None,
) -> None:
    """One notice per assignment, exercise and expiry just booked."""
    if not booked:
        return
    name = _book_name(state, portfolio_id)
    events: list[Event] = []
    for b in booked:
        words = EVENT_WORDS[b.event.kind]
        moved = " Shares moved." if b.shares else ""
        events.append(
            Event(
                category=words.category,
                level="warning",
                urgency=words.urgency,
                title=words.title,
                body=words.body.format(book=name, moved=moved),
                audience=Audience.owner_of(portfolio_id),
                # the client id is a hash of the portfolio and the event id
                dedupe_key=f"option_event:{b.client_ids[0]}",
                deep_link=f"/orders/{quote(b.client_ids[0], safe='')}",
                portfolio_id=portfolio_id,
            )
        )
    _send(state, events, publish)
