"""The one way an order goes to a broker.

Every flow that sends orders (the daily run, the submit job, option combos,
manual orders, algo slices, protective stops and the intraday engine) calls
:func:`send_one`. It

1. holds the portfolio's send lock (:mod:`stonks.production.send_lock`), so
   a reconcile elsewhere leaves the row alone while the order is on its way
   and the kill switch waits for it and sweeps again,
2. reads the halts in force again under the lock (``halts_on``): a stop
   pressed while the sender waited holds the order,
3. claims the client id with a committed ``pending`` row, so a crash never
   leaves an order nobody knows of and two senders never send it twice,
4. hands the order to the broker, and
5. writes what came of it: ``submitted``, ``rejected`` with one plain
   sentence (:mod:`stonks.execution.refusals`; ``paused`` when only the
   market is closed for it now), or ``unknown`` when
   nobody answered (reconciliation settles it, it is never sent twice). A
   reconcile that called the order never arrived meanwhile was wrong and is
   taken back first. One that already saw it at the broker is kept. Then
   the row is synced with the broker by client id.

It never raises for the broker. Nothing was written or sent when the
outcome is ``busy`` or ``halted``.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.protocols import Broker
from stonks.core.types import Order
from stonks.execution.brokers.base import (
    MarketPausedError,
    OrderRejectedError,
    OrderState,
    OrderStateSource,
)
from stonks.execution.order_state import (
    can_transition,
    current_state,
    mark_unknown,
    write_state,
)
from stonks.execution.reconcile import never_arrived, reconcile_order, revive_never_arrived
from stonks.execution.refusals import rejection_words
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.send")

#: ``sent``: the broker took it. ``rejected``: the broker refused it.
#: ``unknown``: no answer, it may be there. ``known``: the client id is in
#: the ledger already, nothing was sent. ``busy``: another send held the
#: portfolio for the whole wait. ``halted``: a halt holds it.
SendOutcome = Literal["sent", "rejected", "unknown", "known", "busy", "halted"]
#: Which earlier end of the same client id may be sent again: none, only a
#: row the broker never received, or any rejected or cancelled row.
Resend = Literal["none", "never_arrived", "ended"]

BUSY_WORDS = "another send for this portfolio is running"


@dataclass(frozen=True)
class SendResult:
    outcome: SendOutcome
    #: Why it was refused in one plain sentence (REQ-LEAD-BRK-9), what the
    #: broker call raised when nobody answered, the halt, or why it waits.
    reason: str | None = None
    #: The sync right after the send booked a fill.
    fill_inserted: bool = False
    #: The exchange has paused the market and nothing left (REQ-LEAD-COIN-10):
    #: the same client id may go out again while its window is open.
    paused: bool = False

    @property
    def held(self) -> bool:
        """Nothing was written or sent: the caller may try again later."""
        return self.outcome in ("busy", "halted")


def send_one(
    state: SqliteState,
    broker: Broker,
    order: Order | Sequence[Order],
    *,
    portfolio_id: str,
    clock: Clock = SYSTEM_CLOCK,
    deliver: Callable[[], object] | None = None,
    resend: Resend = "none",
    halts_on: date | None = None,
    wait: float | None = None,
    without_lock: bool = False,
    on_claim: Callable[[], object] | None = None,
    on_outcome: Callable[[SendResult], object] | None = None,
    unknown_words: Callable[[Exception], str] | None = None,
) -> SendResult:
    """Send ``order`` (or the legs of one combo) for ``portfolio_id``. See
    the module doc.

    ``deliver``: the broker call, default ``broker.place_order(order)``.
    ``halts_on``: the day to read the halts for, ``None`` when the caller
    decides them itself. ``wait``: seconds to wait for another sender,
    default ``send_lock.SEND_WAIT_SECONDS``. ``without_lock``: send after
    the wait even when the lock is still held, for a protective stop, which
    must not be left out. ``on_claim`` and ``on_outcome`` write what goes
    with the row and with its outcome, in the same transactions."""
    from stonks.production import send_lock as locks

    orders = [order] if isinstance(order, Order) else list(order)
    first = orders[0]
    send = deliver or (lambda: broker.place_order(first))
    log = _log.bind(client_id=first.client_id, portfolio_id=portfolio_id)
    with locks.send_lock(
        state, portfolio_id, wait=locks.SEND_WAIT_SECONDS if wait is None else wait
    ) as taken:
        if not taken:
            if not without_lock:
                log.warning("send.busy")
                return SendResult("busy", BUSY_WORDS)
            log.warning("send.without_lock")
        if halts_on is not None:
            why = next(
                (w for o in orders if (w := halt_holding(state, portfolio_id, o, on=halts_on))),
                None,
            )
            if why is not None:
                log.warning("send.halted", reason=why)
                return SendResult("halted", why)
        if not claim_orders(state, orders, portfolio_id, resend=resend, on_claim=on_claim):
            return SendResult("known")
        locks.renew(state, portfolio_id)
        try:
            send()
        except OrderRejectedError as exc:
            log.warning("send.rejected", ticker=first.ticker, error=str(exc))
            why = rejection_words(exc)
            result = SendResult("rejected", why, paused=isinstance(exc, MarketPausedError))
            _settle(state, orders, "rejected", why, clock, result, on_outcome)
            return result
        except Exception as exc:
            log.warning("send.no_answer", ticker=first.ticker, error=str(exc))
            words = (unknown_words or _unknown_words)(exc)
            result = SendResult("unknown", str(exc))
            _settle(state, orders, "unknown", words, clock, result, on_outcome)
            return result
        result = SendResult("sent")
        _settle(state, orders, "submitted", None, clock, result, on_outcome)
        return SendResult("sent", fill_inserted=_sync(state, broker, orders, clock))


def halt_holding(
    state: SqliteState, portfolio_id: str, order: Order, *, on: date, reduces: bool | None = None
) -> str | None:
    """Why a halt in force on ``on`` holds ``order``, or ``None``: a halt of
    new orders holds every one, a halt of buys those that open or grow a
    position. ``reduces``: the caller knows it only shrinks a position
    (default: from the order)."""
    from stonks.production.halts import active_halts, halts_enabled
    from stonks.production.hooks.risk_halts import portfolio_owner

    if not halts_enabled(state):
        return None
    if reduces is None:
        effect = order.position_effect
        reduces = effect == "close" if effect is not None else order.side == "sell"
    halts = active_halts(
        state, on, portfolio_id=portfolio_id, user_id=portfolio_owner(state, portfolio_id)
    )
    holding = [h for h in halts if h.halt == "all" or not reduces]
    return "; ".join(f"{h.kind} ({h.target}): {h.reason}" for h in holding) or None


def claim_orders(
    state: SqliteState,
    orders: Sequence[Order],
    portfolio_id: str,
    *,
    resend: Resend = "never_arrived",
    on_claim: Callable[[], object] | None = None,
) -> bool:
    """Write ``orders`` as ``pending``, the claim to send them, only when
    each is new or ``resend`` lets it go again. One write transaction: of
    two senders that both read no row, one claims and the other sends
    nothing."""
    from stonks.production.ledger import ledger_columns
    from stonks.production.tick import _record_order  # pyright: ignore[reportPrivateUsage]

    scope = portfolio_id if "portfolio_id" in ledger_columns(state, "orders") else None
    with state.transaction():
        for order in orders:
            if not _may_claim(state, order.client_id, resend):
                _log.warning("send.already_claimed", client_id=order.client_id)
                return False
        for order in orders:
            _record_order(state, order, status="pending", portfolio_id=scope)
        if on_claim is not None:
            on_claim()
    return True


def _may_claim(state: SqliteState, client_id: str, resend: Resend) -> bool:
    rows = state.sql("SELECT status FROM orders WHERE client_id = ?", [client_id])
    if not rows:
        return True
    status = rows[0]["status"]
    if resend == "ended":
        return status in ("rejected", "cancelled")
    return resend == "never_arrived" and status == "rejected" and never_arrived(state, client_id)


def _unknown_words(exc: Exception) -> str:
    return f"submit outcome unknown: {exc}"


def _settle(
    state: SqliteState,
    orders: Sequence[Order],
    new: OrderState,
    reason: str | None,
    clock: Clock,
    result: SendResult,
    on_outcome: Callable[[SendResult], object] | None,
) -> None:
    words = reason[:500] if reason is not None else None
    with state.transaction():
        for order in orders:
            cid = order.client_id
            # a reconcile that ran while the send was in flight may have
            # called it never arrived: it was on its way
            revive_never_arrived(state, cid, clock.now())
            if new == "unknown":
                mark_unknown(state, cid, words or "", clock=clock)
                continue
            current = current_state(state, cid)
            if current is not None and can_transition(current, new):
                write_state(state, cid, new, reason=words, clock=clock)
            else:
                # the broker's own word on it is newer than this step
                _log.warning("send.already_synced", client_id=cid, state=current, skipped=new)
        if on_outcome is not None:
            on_outcome(result)


def _sync(state: SqliteState, broker: Broker, orders: Sequence[Order], clock: Clock) -> bool:
    """Book what the broker already did with the order. A failure here is
    left to the next reconcile."""
    if not isinstance(broker, OrderStateSource):
        return False
    filled = False
    for order in orders:
        try:
            synced = reconcile_order(
                broker, state, order.client_id, now=clock.now(), reject_unknown=False
            )
        except Exception as exc:
            _log.warning("send.sync_failed", client_id=order.client_id, error=str(exc))
            continue
        filled = filled or synced.fill_inserted
    return filled


__all__ = [
    "BUSY_WORDS",
    "Resend",
    "SendOutcome",
    "SendResult",
    "claim_orders",
    "halt_holding",
    "send_one",
]
