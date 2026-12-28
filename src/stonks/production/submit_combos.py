"""Sending live option combos from their tickets (roadmap 17.8).

A multi-leg combo is written as one ticket per leg (``options/live/orders.py``).
At submit time :func:`split_combos` pulls those tickets out of the
sendable list and groups them by combo. A combo goes out only when every
leg's ticket is here and sendable: one missing, held or rejected leg holds
them all, so the broker never receives half a spread.

:func:`send_combo` then sends the combo as one order through the broker's
``place_combo``, with the same steps as a single ticket: every leg's order
row is committed ``pending`` first, a rejection fails every leg, and a
submit with no answer leaves every leg ``unknown`` until reconciliation
settles it.

While an option order of an underlying is ``unknown``,
:func:`held_by_unknown` keeps every other option order of that underlying
back, in the same submit run too (REQ-ADV-OPTLIVE-17): the order may be at
the broker, so a second one could double the position. Other underlyings
still trade. The tickets stay approved until their deadline.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Literal

from stonks.core.clock import Clock
from stonks.core.options import is_option_id, parse_contract_id
from stonks.core.protocols import Broker
from stonks.execution.brokers.base import OrderRejectedError, OrderStateSource
from stonks.execution.order_state import (
    current_state,
    mark_unknown,
    unknown_orders,
    write_state,
)
from stonks.execution.reconcile import reconcile_order
from stonks.execution.refusals import rejection_words
from stonks.logging import get_logger
from stonks.options.live.orders import combo_from_legs, combo_size
from stonks.production.tickets import Ticket, set_ticket_status
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.submit_combos")


def _combo_id(ticket: Ticket) -> str | None:
    ctx = ticket.order.decision_context or {}
    value = ctx.get("combo_id")
    return str(value) if value and combo_size(ticket.order) > 1 else None


def split_combos(
    tickets: Sequence[Ticket],
) -> tuple[list[Ticket], list[list[Ticket]], int]:
    """``(single tickets, complete combos, held legs)``. A combo with a leg
    missing from ``tickets`` is held whole."""
    singles: list[Ticket] = []
    groups: dict[str, list[Ticket]] = {}
    for t in tickets:
        cid = _combo_id(t)
        if cid is None:
            singles.append(t)
        else:
            groups.setdefault(cid, []).append(t)
    complete: list[list[Ticket]] = []
    held = 0
    for cid, legs in groups.items():
        if len(legs) == combo_size(legs[0].order):
            complete.append(sorted(legs, key=lambda t: t.client_id))
        else:
            _log.warning("submit.combo_incomplete", combo_id=cid, legs=len(legs))
            held += len(legs)
    return singles, complete, held


#: The ledger's reason on an option order whose submit had no answer.
NO_ANSWER_REASON = (
    "the broker did not answer, so it may or may not have this order: no other option order"
    " goes out for {underlying} until it is checked with the broker"
)


def _underlyings(tickets: Sequence[Ticket]) -> set[str]:
    """The underlyings of the option tickets (shares have none)."""
    return {parse_contract_id(t.ticker).underlying for t in tickets if is_option_id(t.ticker)}


def no_answer_reason(tickets: Sequence[Ticket]) -> str:
    """:data:`NO_ANSWER_REASON` for one option order's tickets. The raw
    error is in the log, never in the ledger a trader reads."""
    return NO_ANSWER_REASON.format(underlying=", ".join(sorted(_underlyings(tickets))))


def _instrument(ticker: str) -> str:
    """What waits together while an order has no answer: the options of one
    underlying, and each share on its own."""
    if is_option_id(ticker):
        return f"options on {parse_contract_id(ticker).underlying}"
    return ticker


def held_by_unknown(state: SqliteState, portfolio_id: str, tickets: Sequence[Ticket]) -> str | None:
    """The instrument of ``tickets`` (one order: a share, or the legs of an
    option order) that has another order in the ``unknown`` state, or
    ``None`` when it may go out (REQ-LEAD-BRK-4, REQ-ADV-OPTLIVE-17)."""
    unknown = unknown_orders(state, portfolio_id)
    if not unknown:
        return None
    wanted = {_instrument(t.ticker) for t in tickets}
    own = {t.client_id for t in tickets}
    marks = ",".join("?" for _ in unknown)
    rows = state.sql(f"SELECT client_id, ticker FROM orders WHERE client_id IN ({marks})", unknown)
    blocked = {_instrument(str(r["ticker"])) for r in rows if r["client_id"] not in own}
    return min(wanted & blocked, default=None)


def send_combo(
    state: SqliteState, broker: Broker, legs: Sequence[Ticket], clock: Clock
) -> Literal["sent", "failed", "known"]:
    from stonks.execution.reconcile import revive_never_arrived
    from stonks.options.live.broker import OptionBroker
    from stonks.production.submit import ENDED, _never_arrived, claim_orders

    now = clock.now
    ids = [t.client_id for t in legs]
    states = {cid: current_state(state, cid) for cid in ids}
    for cid, st in states.items():
        if st == "rejected" and _never_arrived(state, cid):
            states[cid] = None
    ended = [cid for cid, st in states.items() if st in ENDED]
    if ended:
        reason = f"combo leg {ended[0]} is already {states[ended[0]]}; it is never sent again"
        for t in legs:
            set_ticket_status(state, t.id, "failed", now=now(), reason=reason)
        return "failed"
    if any(st is not None for st in states.values()):
        for t in legs:
            set_ticket_status(state, t.id, "submitted", now=now())
        return "known"
    try:
        combo = combo_from_legs([t.order for t in legs])
    except ValueError as exc:
        for t in legs:
            set_ticket_status(state, t.id, "failed", now=now(), reason=str(exc))
        return "failed"
    if not isinstance(broker, OptionBroker):
        for t in legs:
            set_ticket_status(
                state, t.id, "failed", now=now(), reason="the broker cannot trade options"
            )
        return "failed"
    if not claim_orders(state, [t.order for t in legs], legs[0].portfolio_id):
        for t in legs:
            set_ticket_status(state, t.id, "submitted", now=now())
        return "known"
    try:
        broker.place_combo(combo)
    except OrderRejectedError as exc:
        _log.warning("submit.combo_rejected", combo_id=combo.client_id, error=str(exc))
        why = rejection_words(exc)
        with state.transaction():
            for t in legs:
                revive_never_arrived(state, t.client_id, now())
                write_state(state, t.client_id, "rejected", reason=why, clock=clock)
                set_ticket_status(state, t.id, "failed", now=now(), reason=why)
        return "failed"
    except Exception as exc:
        _log.warning("submit.combo_no_answer", combo_id=combo.client_id, error=str(exc))
        reason = no_answer_reason(legs)
        with state.transaction():
            for t in legs:
                revive_never_arrived(state, t.client_id, now())
                mark_unknown(state, t.client_id, reason, clock=clock)
                set_ticket_status(state, t.id, "submitted", now=now(), reason="outcome unknown")
        return "failed"
    with state.transaction():
        for t in legs:
            revive_never_arrived(state, t.client_id, now())
            write_state(state, t.client_id, "submitted", clock=clock)
            set_ticket_status(state, t.id, "submitted", now=now())
    if isinstance(broker, OrderStateSource):
        for cid in ids:
            try:
                reconcile_order(broker, state, cid, reject_unknown=False)
            except Exception as exc:
                _log.warning("submit.sync_failed", client_id=cid, error=str(exc))
    return "sent"
