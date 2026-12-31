"""The last look at an option order that opens a position, right before it
is sent (REQ-LEAD-OPT-2, -4).

A ticket can wait a night for its trader. Between the plan and the send the
strategy may have been stopped, a newer backtest may have failed, or the
broker may have refused the same product. :func:`option_refusals` names the
tickets that may no longer go out, with the reason. A closing order is
never one of them (P28).
"""

from __future__ import annotations

from collections.abc import Sequence

from stonks.core.options import is_option_id, parse_contract_id
from stonks.options.live.documents import buy_refusal
from stonks.options.live.evidence import evidence_of
from stonks.options.live.orders import combo_size
from stonks.options.live.strategy_runs import RUN_KEY, get_run, is_paper_book
from stonks.production.tickets import Ticket
from stonks.store.state import SqliteState


def _combo_key(ticket: Ticket) -> str:
    context = ticket.order.decision_context or {}
    combo = context.get("combo_id")
    return str(combo) if combo and combo_size(ticket.order) > 1 else ticket.id


def option_refusals(
    state: SqliteState, portfolio_id: str, tickets: Sequence[Ticket]
) -> dict[str, str]:
    """Ticket id -> why it may not be sent. The legs of a combo stand and
    fall together."""
    opening = [
        t
        for t in tickets
        if (t.order.decision_context or {}).get("combo_effect") == "open"
        and (is_option_id(t.ticker) or RUN_KEY in (t.order.decision_context or {}))
    ]
    if not opening:
        return {}
    rows = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [portfolio_id])
    real = not is_paper_book(state, portfolio_id)
    owner = rows[0]["owner_id"] if rows else None
    combos: dict[str, list[Ticket]] = {}
    for t in opening:
        combos.setdefault(_combo_key(t), []).append(t)
    out: dict[str, str] = {}
    for legs in combos.values():
        why = _strategy_refusal(state, legs[0], owner, real)
        if why is None and real:
            bought = [
                parse_contract_id(t.ticker).underlying
                for t in legs
                if t.side == "buy" and is_option_id(t.ticker) and t.order.position_effect != "close"
            ]
            why = buy_refusal(state, portfolio_id, bought)
        if why is not None:
            out.update({t.id: why for t in legs})
    return out


def _strategy_refusal(
    state: SqliteState, ticket: Ticket, owner: str | None, real: bool
) -> str | None:
    run_id = (ticket.order.decision_context or {}).get(RUN_KEY)
    if not run_id:
        return None
    run = get_run(state, str(run_id))
    if run is None or not run.running:
        return "the options strategy that asked for this order has stopped"
    return evidence_of(state, owner, run.fingerprint).refusal if real else None
