"""Cancel the orders a portfolio still has working at its broker (TO-08).

The tick submits DAY market orders after the close, and crypto orders are
GTC, so an external broker keeps them queued until the next session. The
kill switch only stops future ticks. This module stops the queued ones:
every non-terminal ledger row of the portfolio (optionally only some
sides) is cancelled through the broker's :class:`OrderCanceller`
capability, then synced with :func:`reconcile_order`, so the ledger shows
what the broker made of it (``cancelled``, or ``filled`` when the fill won
the race) and a partial fill made before the cancel is booked once.

Per-order failures are soft: logged and reported, the row is left for the
next reconcile. An order the broker had nothing to cancel for, and that the
ledger still has working, is reported the same way: its submit may still be
on its way. A broker that stops answering is not asked about every order.
"""

from __future__ import annotations

from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import partial
from typing import Literal

from stonks.core.types import OrderSide
from stonks.execution.brokers.base import GlobalCanceller, OrderCanceller, OrderStateSource
from stonks.execution.reconcile import NON_TERMINAL_STATUSES, reconcile_order
from stonks.logging import get_logger
from stonks.production.auto_pause import is_short_outage
from stonks.production.ledger import ledger_filter
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.cancel")

#: ``orders.status_reason`` of an order the kill switch cancelled.
CANCEL_REASON = "cancelled by the kill switch"
#: After this many orders in a row without an answer the broker is taken as
#: down. Each one may wait for a timeout, and other portfolios wait behind.
NO_ANSWER_LIMIT = 2

#: What one cancel came to: the broker took it (``cancelled``), the order no
#: longer works (``gone``), or it still works (``failed``: the cancel or its
#: sync raised, or the broker had nothing to cancel for it).
CancelResult = Literal["cancelled", "gone", "failed"]


@dataclass(frozen=True)
class CancelSummary:
    #: Orders the broker cancelled.
    cancelled: tuple[str, ...] = ()
    #: Orders the broker had nothing to cancel for (already filled or gone).
    not_cancelled: tuple[str, ...] = ()
    #: Orders that may still work: the cancel or its sync raised, nobody
    #: asked (``unreachable``), or the broker had nothing to cancel while the
    #: ledger has the order working. Left for the next try and reconcile.
    failed: tuple[str, ...] = ()
    #: The broker can't cancel or look orders up; nothing was touched.
    unsupported: bool = False
    #: The broker stopped answering (or was never reached): not asked again.
    unreachable: bool = False


def cancel_working_orders(
    broker: object,
    state: SqliteState,
    *,
    portfolio_id: str,
    sides: Sequence[OrderSide] = ("buy", "sell"),
    openings_only: bool = False,
    global_fallback: bool = False,
    accepted_before: Collection[str] = (),
    now: datetime | None = None,
    on_start: Callable[[list[str]], None] | None = None,
    on_result: Callable[[str, CancelResult], None] | None = None,
) -> CancelSummary:
    """Cancel ``portfolio_id``'s working orders on ``sides`` at ``broker``.
    ``openings_only`` (a reduce-only halt, BE-12): only orders that open a
    position, by their recorded effect (a buy with none opens), so queued
    covers and sells of longs still go through. ``global_fallback``: when
    some cancels fail and the broker offers ``cancel_all``, cancel every
    order at the broker once, then sync the failed rows again (the kill
    switch while a tick owns the orders at IBKR, roadmap 19.17). The caller
    decides it is safe: every order at that broker is to go.
    ``accepted_before``: orders whose cancel this broker took in an earlier
    sweep, so having nothing more to cancel for them is no failure.

    ``on_start`` gets the orders to cancel just before the first one, and
    ``on_result`` each order's result as it comes. Both only report: what
    they raise is logged and the cancels go on."""
    if not isinstance(broker, OrderCanceller) or not isinstance(broker, OrderStateSource):
        _log.warning("cancel.unsupported", portfolio_id=portfolio_id)
        return CancelSummary(unsupported=True)
    now = now or datetime.now(UTC)
    ids = working_order_ids(state, portfolio_id, sides=sides, openings_only=openings_only)
    cancelled: list[str] = []
    not_cancelled: list[str] = []
    failed: list[str] = []
    still_working: list[str] = []
    unreachable = False
    no_answer = 0
    if ids and on_start is not None:
        _report(partial(on_start, ids))

    def result(client_id: str, outcome: CancelResult) -> None:
        if on_result is not None:
            _report(partial(on_result, client_id, outcome))

    for n, client_id in enumerate(ids, start=1):
        try:
            accepted = broker.cancel_order(client_id)
            reconcile_order(broker, state, client_id, now=now, reject_unknown=False)
        except Exception as exc:
            _log.warning("cancel.order_failed", client_id=client_id, error=str(exc))
            failed.append(client_id)
            result(client_id, "failed")
            no_answer = no_answer + 1 if is_short_outage(exc) else 0
            if no_answer < NO_ANSWER_LIMIT:
                continue
            unreachable = True
            for not_asked in ids[n:]:
                if not_asked in accepted_before:
                    result(not_asked, "cancelled")
                else:
                    failed.append(not_asked)
                    result(not_asked, "failed")
            break
        no_answer = 0
        if accepted:
            state.execute(
                "UPDATE orders SET status_reason = ? WHERE client_id = ?",
                [CANCEL_REASON, client_id],
            )
            cancelled.append(client_id)
            result(client_id, "cancelled")
        elif client_id in accepted_before:
            result(client_id, "cancelled")
        elif not _still_working(state, client_id):
            not_cancelled.append(client_id)
            result(client_id, "gone")
        else:
            _log.warning("cancel.still_working", client_id=client_id)
            still_working.append(client_id)
            result(client_id, "failed")
    if failed and global_fallback and isinstance(broker, GlobalCanceller):
        failed, rescued = _cancel_all_then_sync(
            broker.cancel_all, broker, state, [*failed, *still_working], portfolio_id, now
        )
        cancelled.extend(rescued)
        for client_id in rescued:
            result(client_id, "cancelled")
        unreachable = unreachable and not rescued
    else:
        failed += still_working
    _log.warning(
        "cancel.done",
        portfolio_id=portfolio_id,
        cancelled=len(cancelled),
        not_cancelled=len(not_cancelled),
        failed=len(failed),
        unreachable=unreachable,
    )
    return CancelSummary(
        cancelled=tuple(cancelled),
        not_cancelled=tuple(not_cancelled),
        failed=tuple(failed),
        unreachable=unreachable,
    )


def _report(call: Callable[[], None]) -> None:
    """A report never stops a cancel."""
    try:
        call()
    except Exception as exc:
        _log.warning("cancel.report_failed", error=str(exc))


def working_order_ids(
    state: SqliteState,
    portfolio_id: str,
    *,
    sides: Sequence[OrderSide] = ("buy", "sell"),
    openings_only: bool = False,
) -> list[str]:
    """The client ids of ``portfolio_id``'s orders still working, as the
    ledger has them, oldest first. Reads the state store only, so it
    answers while the broker is down (REQ-EXEC-HALT-10)."""
    status_ph = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    side_ph = ",".join("?" for _ in sides)
    where, params = ledger_filter(state, "orders", portfolio_id)
    opening = ""
    if openings_only:
        opening = (
            " AND (position_effect = 'open' OR (position_effect IS NULL AND side = 'buy'))"
            if _has_effect(state)
            else " AND side = 'buy'"
        )
    rows = state.sql(
        f"SELECT client_id FROM orders WHERE status IN ({status_ph}) AND side IN ({side_ph})"
        f"{opening} AND {where} ORDER BY created_at, client_id",
        [*NON_TERMINAL_STATUSES, *sides, *params],
    )
    return [r["client_id"] for r in rows]


def _still_working(state: SqliteState, client_id: str) -> bool:
    rows = state.sql("SELECT status FROM orders WHERE client_id = ?", [client_id])
    return bool(rows) and rows[0]["status"] in NON_TERMINAL_STATUSES


def sweep_after_sends(
    broker: object | None,
    state: SqliteState,
    first: CancelSummary,
    *,
    portfolio_id: str,
    openings_only: bool = False,
    global_fallback: bool = False,
    wait: float | None = None,
    on_start: Callable[[list[str]], None] | None = None,
    on_result: Callable[[str, CancelResult], None] | None = None,
) -> CancelSummary:
    """The kill switch's second sweep (finding 164). Waits up to ``wait``
    seconds for a send in flight on ``portfolio_id`` to end (its send lock),
    then cancels what is still working beyond ``first``. When the wait runs
    out, whatever is still working is reported failed, so the
    ``halt_cancels`` job tries it again once the broker lists it. After a
    ``first`` that found the broker ``unreachable`` it only waits and
    reports: the broker is not asked again. ``on_start`` and ``on_result``
    hear of the second sweep's cancels, as in :func:`cancel_working_orders`.
    Never raises for the lock."""
    from stonks.production import send_lock as locks

    wait = locks.KILL_WAIT_SECONDS if wait is None else wait
    with locks.send_lock(state, portfolio_id, wait=wait) as taken:
        left = [
            c
            for c in working_order_ids(state, portfolio_id, openings_only=openings_only)
            if c not in first.cancelled
        ]
        if first.unreachable:
            return replace(first, failed=tuple(left))
        if not left:
            return first
        again = cancel_working_orders(
            broker,
            state,
            portfolio_id=portfolio_id,
            openings_only=openings_only,
            global_fallback=global_fallback,
            accepted_before=first.cancelled,
            on_start=on_start,
            on_result=on_result,
        )
        failed = list(again.failed)
        if not taken:
            _log.warning("cancel.sends_still_running", portfolio_id=portfolio_id)
            still = working_order_ids(state, portfolio_id, openings_only=openings_only)
            failed += [c for c in still if c not in again.cancelled and c not in failed]
    return CancelSummary(
        cancelled=(*first.cancelled, *(c for c in again.cancelled if c not in first.cancelled)),
        not_cancelled=tuple(c for c in again.not_cancelled if c not in failed),
        failed=tuple(failed),
        unsupported=again.unsupported,
        unreachable=again.unreachable,
    )


def _cancel_all_then_sync(
    cancel_all: Callable[[], int],
    broker: OrderStateSource,
    state: SqliteState,
    failed: list[str],
    portfolio_id: str,
    now: datetime,
) -> tuple[list[str], list[str]]:
    """One global cancel, then each failed row synced again. Returns the
    rows still failed and the ones now cancelled."""
    try:
        count = cancel_all()
    except Exception as exc:
        _log.warning("cancel.global_failed", portfolio_id=portfolio_id, error=str(exc))
        return failed, []
    _log.warning("cancel.global_fallback", portfolio_id=portfolio_id, open_orders=count)
    still: list[str] = []
    rescued: list[str] = []
    for client_id in failed:
        try:
            reconcile_order(broker, state, client_id, now=now, reject_unknown=False)
        except Exception as exc:
            _log.warning("cancel.order_failed", client_id=client_id, error=str(exc))
            still.append(client_id)
            continue
        rows = state.sql("SELECT status FROM orders WHERE client_id = ?", [client_id])
        if rows and rows[0]["status"] == "cancelled":
            state.execute(
                "UPDATE orders SET status_reason = ? WHERE client_id = ?",
                [CANCEL_REASON, client_id],
            )
            rescued.append(client_id)
        else:
            still.append(client_id)
    return still, rescued


def _has_effect(state: SqliteState) -> bool:
    rows = state.sql("SELECT name FROM pragma_table_info('orders')")
    return any(r["name"] == "position_effect" for r in rows)
