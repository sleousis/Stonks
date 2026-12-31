"""Sync broker order statuses and fills into the ``orders`` / ``fills`` tables.

Three paths, picked by broker capability:

- **Execution path** (brokers implementing ``ExecutionSource``, e.g. the
  IBKR adapter, roadmap 19.1): fills are booked from the broker's
  executions, one row per execution id (``fills.broker_exec_id``, unique
  per portfolio), so a repeat is a no-op and a commission that arrives
  later updates the fill's fee. The order's status and broker id then
  come from ``get_order_state`` when the broker has it, without booking a
  second, cumulative fill. Otherwise they come from the booked quantity.

- **Order-state path** (brokers implementing ``OrderStateSource``, e.g.
  Alpaca): every non-terminal row in ``orders`` is looked up by client_id
  (``reconcile_order``, also used by the tick right after each submit).
  Rows are written ``pending`` before submission, so a row the broker never
  saw (no broker id, no fills) is marked ``rejected`` with a reason.
  The broker's *cumulative* filled quantity is compared with what ``fills``
  already holds for that order, and only the difference is inserted. That
  makes the sync idempotent by construction and works from a fresh,
  stateless process (orders placed by an earlier tick).
- **Fill-list path** (everything else, e.g. ``SimulatedBroker``): the fills
  returned by ``broker.reconcile()`` are inserted unless an identical fill
  (same order, quantity, price, timestamp) is already recorded. Such brokers
  report completed fills only, so an order with a fill becomes ``filled``.

Both paths only touch the orders of one portfolio (``portfolio_id``,
default the default portfolio): a broker account backs exactly one
portfolio, so another portfolio's pending order must never be looked up
there (and rejected as "never received") nor receive its fills.

Per-order broker failures are soft: logged, reported in the summary, and
the order is left untouched for the next run.

Every status change goes through the order state machine
(``execution.order_state``): the fine ``orders.state`` and the coarse
``status`` move together, and a change the machine forbids (a terminal
order the broker now reports as working, say) is refused and reported as a
failed order. ``unknown`` orders (a timed-out submit or cancel) are
resolved here by client id. :func:`startup_reconcile` is the check a submit
window waits for.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.clock import SYSTEM_CLOCK, Clock, FixedClock
from stonks.core.protocols import Broker
from stonks.core.types import Fill, Order
from stonks.execution.brokers.base import (
    LOOKUP_PLACES,
    QTY_EPSILON,
    BrokerOrderState,
    Execution,
    ExecutionSource,
    LookupPlace,
    OpenOrderSource,
    OrderLookupScope,
    OrderState,
    OrderStateSource,
    PastExecutionSource,
    delta_fill,
)
from stonks.execution.fee_fx import stamp_fee_rates
from stonks.execution.order_state import (
    IllegalTransitionError,
    can_transition,
    current_state,
    ledger_status,
    state_from_status,
    unknown_orders,
)
from stonks.execution.refusals import PAUSED_SENTENCES, refusal_sentence
from stonks.ingest.redact import redact_secrets
from stonks.logging import get_logger
from stonks.production.ledger import ledger_columns, ledger_filter
from stonks.store.state import SqliteState

_log = get_logger("stonks.execution.reconcile")

NON_TERMINAL_STATUSES = ("pending", "partially_filled")
NOT_FOUND_REASON = "not found at the broker: the submission never arrived"
#: How long an order the broker took (``submitted``) stays out of the
#: never-arrived rule: a broker may list an order a moment after it took it.
NEVER_ARRIVED_GRACE = timedelta(minutes=2)
#: How far back the execution path asks for executions: brokers keep about
#: a day (orders must settle the same session, the end-of-day check says).
EXECUTIONS_LOOKBACK = timedelta(days=1)


@dataclass(frozen=True)
class ReconcileSummary:
    orders_checked: int = 0
    orders_updated: int = 0
    fills_inserted: int = 0
    unknown_orders: tuple[str, ...] = ()
    failed_orders: tuple[str, ...] = ()
    orphan_fills: tuple[str, ...] = ()
    #: When the oldest fill booked from the broker's official record
    #: happened (``None``: none was).
    oldest_fill: datetime | None = None


def reconcile_orders(
    broker: Broker,
    state: SqliteState,
    *,
    now: datetime | None = None,
    portfolio_id: str = DEFAULT_PORTFOLIO_ID,
) -> ReconcileSummary:
    """Sync the orders of ``portfolio_id`` (the portfolio ``broker`` trades)."""
    now = now or datetime.now(UTC)
    if isinstance(broker, ExecutionSource):
        summary = _reconcile_by_executions(broker, state, now, portfolio_id)
    elif isinstance(broker, OrderStateSource):
        summary = _reconcile_by_order_state(broker, state, now, portfolio_id)
    else:
        summary = _reconcile_by_fill_list(broker, state, now, portfolio_id)
    _log.info(
        "reconcile.done",
        orders_checked=summary.orders_checked,
        orders_updated=summary.orders_updated,
        fills_inserted=summary.fills_inserted,
        unknown=len(summary.unknown_orders),
        failed=len(summary.failed_orders),
        orphans=len(summary.orphan_fills),
    )
    if summary.fills_inserted:
        # A push per filled order on a real-money portfolio (REQ-EXEC-OPS-7);
        # paper sends nothing. Never raises.
        from stonks.production.fill_alerts import notify_live_fills
        from stonks.production.new_strategy_watch import notify_watched_fills

        since = min(now - EXECUTIONS_LOOKBACK, summary.oldest_fill or now)
        notify_live_fills(state, portfolio_id, since=since)
        # and the admin who approved a new strategy (REQ-STRAT-MON-6)
        notify_watched_fills(state, portfolio_id, since=since, on=now.date())
    return summary


# ---- order-state path --------------------------------------------------------


def _reconcile_by_order_state(
    broker: OrderStateSource,
    state: SqliteState,
    now: datetime,
    portfolio_id: str,
    *,
    book_fill: bool = True,
    client_ids: Sequence[str] | None = None,
    reject_unknown: bool = True,
) -> ReconcileSummary:
    rows = _open_client_ids(state, portfolio_id) if client_ids is None else list(client_ids)
    updated = inserted = 0
    unknown: list[str] = []
    failed: list[str] = []
    for client_id in rows:
        try:
            outcome = reconcile_order(
                broker,
                state,
                client_id,
                now=now,
                book_fill=book_fill,
                reject_unknown=reject_unknown,
            )
        except Exception as exc:
            _log.warning("reconcile.order_failed", client_id=client_id, error=str(exc))
            failed.append(client_id)
            continue
        if outcome.unknown:
            unknown.append(client_id)
        updated += outcome.updated
        inserted += outcome.fill_inserted
    return ReconcileSummary(
        orders_checked=len(rows),
        orders_updated=updated,
        fills_inserted=inserted,
        unknown_orders=tuple(unknown),
        failed_orders=tuple(failed),
    )


def _open_client_ids(state: SqliteState, portfolio_id: str) -> list[str]:
    """The non-terminal orders of ``portfolio_id``, oldest first."""
    placeholders = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    where, params = ledger_filter(state, "orders", portfolio_id)
    rows = state.sql(
        f"SELECT client_id FROM orders WHERE status IN ({placeholders}) AND {where}"
        " ORDER BY created_at",
        [*NON_TERMINAL_STATUSES, *params],
    )
    return [r["client_id"] for r in rows]


@dataclass(frozen=True)
class OrderSync:
    """What ``reconcile_order`` did to one ledger row."""

    #: The broker has never seen the client_id.
    unknown: bool = False
    #: The row's status / broker_order_id / reason changed.
    updated: bool = False
    fill_inserted: bool = False


def reconcile_order(
    broker: OrderStateSource,
    state: SqliteState,
    client_id: str,
    *,
    now: datetime | None = None,
    reject_unknown: bool = True,
    book_fill: bool | None = None,
) -> OrderSync:
    """Sync one ``orders`` row with the broker's state for its client_id:
    book the not-yet-recorded fill delta and update status and
    broker_order_id, in one transaction. Broker errors propagate.

    Rows are written ``pending`` *before* submission, so a row the broker
    has never seen, with no broker id and no fills, was never received (the
    process died between the write and the submit): it becomes ``rejected``
    with a reason, which also lets a same-day rerun resubmit it. A row with
    a broker id or fills was received, so "not found" there is a broker
    anomaly and the row is left alone. ``reject_unknown=False`` never
    rejects (right after a submit the broker may not list the order yet).
    ``book_fill=False`` syncs status and broker id only: brokers that
    report executions book their fills from those (roadmap 19.1). The
    default (``None``) books the cumulative fill only at a broker that does
    not report executions, so a fill is never booked once here and again
    by its execution id."""
    now = now or datetime.now(UTC)
    if book_fill is None:
        book_fill = not isinstance(broker, ExecutionSource)
    broker_state = broker.get_order_state(client_id)
    if broker_state is None:
        _log.warning("reconcile.order_unknown_to_broker", client_id=client_id)
        rejected = reject_unknown and _reject_absent(broker, state, client_id, now)
        return OrderSync(unknown=True, updated=rejected)

    current = current_state(state, client_id)
    revived = current == "rejected" and never_arrived(state, client_id)
    if revived:
        # rejected only because the broker had not listed it yet: it did
        # arrive, so it follows the broker from where a sent order stands
        current = "submitted"
    target = broker_target(broker_state, current)
    if current is not None and not can_transition(current, target):
        _log.warning(
            "reconcile.illegal_transition", client_id=client_id, current=current, broker=target
        )
        raise IllegalTransitionError(
            f"order {client_id}: the broker reports {target} but the ledger has {current}"
        )
    with state.transaction():
        booked_qty, booked_notional, booked_fee, booked_units = _booked(state, client_id)
        fill = (
            delta_fill(
                broker_state,
                recorded_quantity=booked_qty,
                recorded_notional=booked_notional,
                filled_at=broker_state.updated_at or now,
                fee=max(broker_state.fee - booked_fee, 0.0),
                fee_units=max(broker_state.fee_units - booked_units, 0.0),
            )
            if book_fill
            else None
        )
        if fill is not None:
            _insert_fill(state, fill)
        status = ledger_status(target)
        if revived and target != "rejected":
            state.execute("UPDATE orders SET status_reason = NULL WHERE client_id = ?", [client_id])
        if _has_state(state):
            cur = state.execute(
                """
                UPDATE orders
                   SET status = ?, state = ?, broker_order_id = ?, updated_at = ?
                 WHERE client_id = ?
                   AND (status IS NOT ? OR state IS NOT ? OR broker_order_id IS NOT ?)
                """,
                [
                    status,
                    target,
                    broker_state.broker_order_id,
                    _iso(now),
                    client_id,
                    status,
                    target,
                    broker_state.broker_order_id,
                ],
            )
        else:  # pragma: no cover - a state DB before migration 028
            cur = state.execute(
                "UPDATE orders SET status = ?, broker_order_id = ?, updated_at = ?"
                " WHERE client_id = ? AND (status IS NOT ? OR broker_order_id IS NOT ?)",
                [status, broker_state.broker_order_id, _iso(now), client_id, status,
                 broker_state.broker_order_id],
            )  # fmt: skip
        if target == "rejected":
            _explain_rejection(state, broker_state)
    return OrderSync(updated=revived or cur.rowcount > 0, fill_inserted=fill is not None)


def _explain_rejection(state: SqliteState, broker_state: BrokerOrderState) -> None:
    """Say why the broker rejected an order it had taken first, once, in
    plain words (REQ-LEAD-BRK-9). A reason already stored stays."""
    cur = state.execute(
        "UPDATE orders SET status_reason = ? WHERE client_id = ? AND status_reason IS NULL",
        [refusal_sentence(broker_state.reason, broker_state.refusal), broker_state.client_id],
    )
    if cur.rowcount:
        _log.warning(
            "reconcile.rejected_by_broker",
            client_id=broker_state.client_id,
            error=redact_secrets(broker_state.reason or ""),
        )


def never_arrived(state: SqliteState, client_id: str) -> bool:
    """The order was marked rejected only because the broker never saw it:
    no broker lists it, or the exchange had paused its market and Stonks
    sent nothing (REQ-LEAD-COIN-10)."""
    rows = state.sql("SELECT status_reason FROM orders WHERE client_id = ?", [client_id])
    if not rows:
        return False
    reason = rows[0]["status_reason"]
    return reason == NOT_FOUND_REASON or reason in PAUSED_SENTENCES


def revive_never_arrived(state: SqliteState, client_id: str, now: datetime) -> bool:
    """Put an order rejected as never arrived back to ``submitted``: it was
    sent after all (a reconcile ran while the send was in flight)."""
    state_set = ", state = 'submitted'" if _has_state(state) else ""
    cur = state.execute(
        f"UPDATE orders SET status = 'pending', status_reason = NULL, updated_at = ?{state_set}"
        " WHERE client_id = ? AND status = 'rejected' AND status_reason = ?",
        [_iso(now), client_id, NOT_FOUND_REASON],
    )
    if cur.rowcount:
        _log.warning("reconcile.order_arrived_late", client_id=client_id)
    return cur.rowcount > 0


def broker_target(broker_state: BrokerOrderState, current: OrderState | None) -> OrderState:
    """The state the broker's answer moves an order to. A broker that only
    reports the coarse ``pending`` means the order is working: ``accepted``
    for a row that was not yet known to be at the broker, else its current
    working state stays."""
    if broker_state.state is not None:
        return broker_state.state
    coarse = state_from_status(broker_state.status)
    if coarse != "pending":
        return coarse
    if current in (None, "pending", "submitted", "unknown"):
        return "accepted"
    return current


def unsearched_places(broker: object, client_id: str, now: datetime) -> tuple[LookupPlace, ...]:
    """The places that do not prove ``client_id`` absent at ``broker``:
    those its lookup does not cover and it cannot list, and those whose
    list does hold the order (REQ-LEAD-BRK-4). Empty: the order is in none
    of the open orders, the ended orders and the fills."""
    covered: set[LookupPlace] = (
        set(broker.order_lookup_covers) if isinstance(broker, OrderLookupScope) else set()
    )
    found: list[LookupPlace] = []
    if isinstance(broker, OpenOrderSource):
        covered.add("open")
        if any(o.client_id == client_id for o in broker.open_orders()):
            found.append("open")
    if isinstance(broker, ExecutionSource):
        covered.add("fills")
        if any(e.client_id == client_id for e in broker.executions(now - EXECUTIONS_LOOKBACK)):
            found.append("fills")
    return tuple(p for p in LOOKUP_PLACES if p not in covered or p in found)


def _has_state(state: SqliteState) -> bool:
    return "state" in ledger_columns(state, "orders")


def _reject_absent(broker: object, state: SqliteState, client_id: str, now: datetime) -> bool:
    """Reject an order its broker does not know as never received. A send
    with no answer (``unknown``) counts as never received only once the
    broker's open orders, ended orders and fills were all searched
    (REQ-LEAD-BRK-4). Until then it stays unknown and the submit window
    stays shut."""
    if current_state(state, client_id) == "unknown":
        missing = unsearched_places(broker, client_id, now)
        if missing:
            _log.warning(
                "reconcile.unknown_not_proven_absent", client_id=client_id, missing=missing
            )
            return False
    return _reject_never_received(state, client_id, now)


def _reject_never_received(state: SqliteState, client_id: str, now: datetime) -> bool:
    # pending, submitted, accepted and unknown may become rejected: the
    # broker never had it. A pending cancel is left for the next check, and
    # so is an order sent a moment ago or a row whose portfolio has a send
    # in flight elsewhere: the broker may not list that order yet.
    if _maybe_in_flight(state, client_id, now):
        return False
    with_state = _has_state(state)
    state_set = ", state = 'rejected'" if with_state else ""
    not_cancelling = "COALESCE(state, 'pending') <> 'pending_cancel'" if with_state else "1 = 1"
    cur = state.execute(
        f"""
        UPDATE orders
           SET status = 'rejected', status_reason = ?, updated_at = ?{state_set}
         WHERE client_id = ?
           AND status = 'pending'
           AND {not_cancelling}
           AND broker_order_id IS NULL
           AND NOT EXISTS (SELECT 1 FROM fills WHERE order_client_id = orders.client_id)
        """,
        [NOT_FOUND_REASON, _iso(now), client_id],
    )
    if cur.rowcount:
        _log.warning("reconcile.order_never_received", client_id=client_id)
    return cur.rowcount > 0


def _maybe_in_flight(state: SqliteState, client_id: str, now: datetime) -> bool:
    from stonks.production.send_lock import sending_elsewhere

    cols = ledger_columns(state, "orders")
    pick = ["updated_at"]
    pick += [c for c in ("portfolio_id", "state") if c in cols]
    rows = state.sql(f"SELECT {', '.join(pick)} FROM orders WHERE client_id = ?", [client_id])
    if not rows:
        return False
    row = rows[0]
    order_state = row["state"] if "state" in cols else None
    if order_state == "submitted":
        # the broker took it a moment ago and may not list it yet
        return _within_grace(row["updated_at"], now)
    if order_state not in (None, "pending"):
        # a submit that timed out (unknown) has ended
        return False
    # written before its send: on its way only while a send for its
    # portfolio runs elsewhere. A pass that crashed holds no lock, so its
    # row is called never arrived at once and a rerun may send it again.
    portfolio_id = row["portfolio_id"] if "portfolio_id" in cols else None
    return sending_elsewhere(state, portfolio_id)


def _within_grace(updated_at: object, now: datetime) -> bool:
    try:
        written = datetime.fromisoformat(str(updated_at))
    except ValueError:
        return False
    if written.tzinfo is None:
        written = written.replace(tzinfo=UTC)
    return abs(now - written) < NEVER_ARRIVED_GRACE


def _booked(state: SqliteState, client_id: str) -> tuple[float, float, float, float]:
    """The quantity, notional, fee and fee taken in the coin already booked
    for the order, as the broker counts them: before a fee in the coin."""
    units = "fee_units" if "fee_units" in ledger_columns(state, "fills") else "0"
    row = state.sql(
        f"SELECT COALESCE(SUM(quantity + {units}), 0) AS qty,"
        f" COALESCE(SUM((quantity + {units}) * price), 0) AS notional,"
        f" COALESCE(SUM(fee), 0) AS fee, COALESCE(SUM(ABS({units})), 0) AS units"
        " FROM fills WHERE order_client_id = ?",
        [client_id],
    )[0]
    return float(row["qty"]), float(row["notional"]), float(row["fee"]), float(row["units"])


# ---- execution path (roadmap 19.1) ----------------------------------------------


@dataclass(frozen=True)
class ExecutionBooking:
    """What :func:`book_executions` did."""

    fills_inserted: int = 0
    fees_updated: int = 0
    orders_updated: int = 0
    #: Execution ids with no order of this portfolio (a manual trade in a
    #: shared account, or another portfolio's order). Never booked here.
    orphan_executions: tuple[str, ...] = ()


def book_executions(
    state: SqliteState,
    executions: Sequence[Execution],
    *,
    portfolio_id: str = DEFAULT_PORTFOLIO_ID,
    clock: Clock = SYSTEM_CLOCK,
) -> ExecutionBooking:
    """Book ``executions`` as fills of ``portfolio_id``'s orders, one row
    per execution id. A known execution only updates its fee when the
    commission is now known and differs. Orders that gained a fill become
    ``filled`` or ``partially_filled`` from the booked quantity (a broker
    with order state corrects that right after, in :func:`reconcile_orders`)."""
    now = clock.now()
    where, params = ledger_filter(state, "orders", portfolio_id)
    inserted = fees = updated = 0
    orphans: list[str] = []
    touched: set[str] = set()
    for ex in executions:
        rows = state.sql(
            f"SELECT client_id FROM orders WHERE client_id = ? AND {where}",
            [ex.client_id, *params],
        )
        if not rows:
            _log.warning(
                "reconcile.execution_without_order",
                broker_exec_id=ex.broker_exec_id,
                client_id=ex.client_id,
            )
            orphans.append(ex.broker_exec_id)
            continue
        with state.transaction():
            known = _fill_by_exec(state, ex.broker_exec_id, portfolio_id)
            if known is None:
                _insert_fill(state, ex.to_fill(), portfolio_id=portfolio_id)
                inserted += 1
                touched.add(ex.client_id)
            elif ex.commission is not None and (
                abs(float(known["fee"]) - ex.commission) > 1e-12
                or known["fee_currency"] != ex.commission_currency
            ):
                # a fee in another currency than before needs its own rate
                state.execute(
                    "UPDATE fills SET fee = ?, fee_currency = ?, fee_fx_rate ="
                    " CASE WHEN fee_currency IS ? THEN fee_fx_rate END WHERE id = ?",
                    [
                        ex.commission,
                        ex.commission_currency,
                        ex.commission_currency,
                        known["id"],
                    ],
                )
                fees += 1
    for client_id in sorted(touched):
        updated += _status_from_booked(state, client_id, now)
    if inserted or fees:
        # REQ-EXEC-ORD-7: a fee in the book's own currency needs no lookup
        stamp_fee_rates(state, portfolio_id=portfolio_id)
    return ExecutionBooking(
        fills_inserted=inserted,
        fees_updated=fees,
        orders_updated=updated,
        orphan_executions=tuple(orphans),
    )


def _fill_by_exec(state: SqliteState, exec_id: str, portfolio_id: str) -> Any:
    where, params = ledger_filter(state, "fills", portfolio_id)
    rows = state.sql(
        f"SELECT id, fee, fee_currency FROM fills WHERE broker_exec_id = ? AND {where}",
        [exec_id, *params],
    )
    return rows[0] if rows else None


def _status_from_booked(state: SqliteState, client_id: str, now: datetime) -> int:
    order = state.sql("SELECT quantity FROM orders WHERE client_id = ?", [client_id])[0]
    booked, _, _ = _booked(state, client_id)
    status: OrderState = (
        "filled" if booked >= float(order["quantity"]) - QTY_EPSILON else "partially_filled"
    )
    current = current_state(state, client_id)
    if current is None or current == status or not can_transition(current, status):
        return 0
    state_set = ", state = ?" if _has_state(state) else ""
    extra = [status] if state_set else []
    cur = state.execute(
        f"UPDATE orders SET status = ?, updated_at = ?{state_set} WHERE client_id = ?",
        [status, _iso(now), *extra, client_id],
    )
    return cur.rowcount


def _reconcile_by_executions(
    broker: ExecutionSource, state: SqliteState, now: datetime, portfolio_id: str
) -> ReconcileSummary:
    # the orders open before booking: one that the executions fill still
    # needs its broker id and final status from the broker
    open_ids = _open_client_ids(state, portfolio_id)
    booking = book_executions(
        state,
        broker.executions(now - EXECUTIONS_LOOKBACK),
        portfolio_id=portfolio_id,
        clock=FixedClock(now),
    )
    if isinstance(broker, OrderStateSource):
        # nothing is rejected as never received before the official record
        # (past executions) was asked: a timed-out submit may have filled
        # while Stonks was off (REQ-EXEC-DOWN-5)
        synced = _reconcile_by_order_state(
            broker,
            state,
            now,
            portfolio_id,
            book_fill=False,
            client_ids=open_ids,
            reject_unknown=False,
        )
        past, oldest = _book_past_executions(
            broker, state, now, portfolio_id, synced.unknown_orders
        )
        still_open = set(_open_client_ids(state, portfolio_id))
        unknown = tuple(c for c in synced.unknown_orders if c in still_open)
        rejected = sum(_reject_absent(broker, state, c, now) for c in unknown)
        return ReconcileSummary(
            orders_checked=synced.orders_checked,
            orders_updated=synced.orders_updated
            + booking.orders_updated
            + past.orders_updated
            + rejected,
            fills_inserted=booking.fills_inserted + past.fills_inserted,
            unknown_orders=unknown,
            failed_orders=synced.failed_orders,
            orphan_fills=booking.orphan_executions,
            oldest_fill=oldest,
        )
    return ReconcileSummary(
        orders_updated=booking.orders_updated,
        fills_inserted=booking.fills_inserted,
        orphan_fills=booking.orphan_executions,
    )


def _book_past_executions(
    broker: object,
    state: SqliteState,
    now: datetime,
    portfolio_id: str,
    unknown: Sequence[str],
) -> tuple[ExecutionBooking, datetime | None]:
    """Fills that happened while Stonks was off for longer than the broker's
    session keeps them (REQ-EXEC-DOWN-5). The open orders the broker no
    longer knows, and protective stops it calls filled with no execution
    booked, are looked up in its official record and booked by execution
    id, so a repeat adds nothing. Returns the booking and the moment of the
    oldest fill. An unreadable record changes nothing."""
    from stonks.production.live.lost_stops import filled_without_fills

    still_open = set(_open_client_ids(state, portfolio_id))
    wanted = [c for c in unknown if c in still_open]
    wanted += [c for c in filled_without_fills(state, portfolio_id) if c not in wanted]
    if not wanted or not isinstance(broker, PastExecutionSource):
        return ExecutionBooking(), None
    try:
        found = broker.past_executions(wanted)
    except Exception as exc:
        _log.warning("reconcile.past_executions_failed", error=str(exc))
        return ExecutionBooking(), None
    marks = ",".join("?" for _ in wanted)
    tickers = {
        r["client_id"]: r["ticker"]
        for r in state.sql(
            f"SELECT client_id, ticker FROM orders WHERE client_id IN ({marks})", wanted
        )
    }
    ours = [
        replace(e, ticker=tickers[e.client_id], executed_at=min(e.executed_at, now))
        for e in found
        if e.client_id in tickers
    ]
    booking = book_executions(state, ours, portfolio_id=portfolio_id, clock=FixedClock(now))
    if booking.fills_inserted:
        _log.info("reconcile.past_fills_booked", fills=booking.fills_inserted)
    return booking, min((e.executed_at for e in ours), default=None)


# ---- fill-list path -----------------------------------------------------------


def _reconcile_by_fill_list(
    broker: Broker, state: SqliteState, now: datetime, portfolio_id: str
) -> ReconcileSummary:
    fills = broker.reconcile()
    where, params = ledger_filter(state, "orders", portfolio_id)
    updated = inserted = 0
    orphans: list[str] = []
    checked: set[str] = set()
    for fill in fills:
        client_id = fill.order_client_id
        checked.add(client_id)
        if not state.sql(
            f"SELECT 1 FROM orders WHERE client_id = ? AND {where}", [client_id, *params]
        ):
            _log.warning("reconcile.fill_without_order", client_id=client_id)
            orphans.append(client_id)
            continue
        with state.transaction():
            if not _fill_exists(state, fill):
                _insert_fill(state, fill)
                inserted += 1
            if _has_state(state):
                # the fine state moves with the status (found by the broker
                # conformance suite, REQ-LEAD-BRK-2): a working order whose
                # fill arrived is filled, an ended one keeps its state
                working = "('pending', 'submitted', 'accepted', 'partially_filled', 'unknown')"
                cur = state.execute(
                    "UPDATE orders SET status = 'filled', updated_at = ?,"
                    f" state = CASE WHEN COALESCE(state, 'pending') IN {working}"
                    " THEN 'filled' ELSE state END"
                    " WHERE client_id = ? AND (status IS NOT 'filled'"
                    f" OR COALESCE(state, 'pending') IN {working})",
                    [_iso(now), client_id],
                )
            else:  # pragma: no cover - a state DB before migration 028
                cur = state.execute(
                    "UPDATE orders SET status = 'filled', updated_at = ?"
                    " WHERE client_id = ? AND status IS NOT 'filled'",
                    [_iso(now), client_id],
                )
            updated += cur.rowcount
    return ReconcileSummary(
        orders_checked=len(checked),
        orders_updated=updated,
        fills_inserted=inserted,
        orphan_fills=tuple(orphans),
    )


def _fill_exists(state: SqliteState, fill: Fill) -> bool:
    rows = state.sql(
        "SELECT 1 FROM fills WHERE order_client_id = ? AND quantity = ? AND price = ?"
        " AND filled_at = ?",
        [fill.order_client_id, fill.quantity, fill.price, _iso(fill.filled_at)],
    )
    return bool(rows)


# ---- shared -------------------------------------------------------------------


def _insert_fill(state: SqliteState, fill: Fill, *, portfolio_id: str | None = None) -> None:
    # Same timestamp format as production.tick._record_fill so rows written
    # by either path compare equal. The arrival price (TCA, BL-32) of a
    # broker fill is the next session's open: copied from the order when
    # production.tca.refresh_benchmarks already recorded it, else filled in
    # by that refresh later.
    columns = ledger_columns(state, "fills")
    extra = fill_live_values(fill, columns)
    if portfolio_id is not None and "portfolio_id" in columns:
        extra["portfolio_id"] = portfolio_id
    names = ["order_client_id", "ticker", "quantity", "price", "fee", "filled_at", *extra]
    values: list[Any] = [
        fill.order_client_id,
        fill.ticker,
        # a fee in the coin leaves the holding too (REQ-LEAD-COIN-12)
        fill.quantity - extra.get("fee_units", 0.0),
        fill.price,
        fill.fee,
        _iso(fill.filled_at),
        *extra.values(),
    ]
    marks = ["?"] * len(values)
    if "arrival_price" in columns:
        names.append("arrival_price")
        marks.append("(SELECT benchmark_price FROM orders WHERE client_id = ?)")
        values.append(fill.order_client_id)
    state.execute(
        f"INSERT INTO fills ({', '.join(names)}) VALUES ({', '.join(marks)})",
        values,
    )


def order_live_values(order: Order, columns: frozenset[str]) -> dict[str, Any]:
    """The live order columns (migration 028) worth writing for ``order``:
    only values that differ from the default, and only when the column
    exists."""
    values: dict[str, Any] = {}
    if order.stop_price is not None and "stop_price" in columns:
        values["stop_price"] = order.stop_price
    if order.time_in_force is not None and "time_in_force" in columns:
        values["time_in_force"] = order.time_in_force
    if order.outside_rth and "outside_rth" in columns:
        values["outside_rth"] = 1
    if order.oca_group is not None and "oca_group" in columns:  # migration 034
        values["oca_group"] = order.oca_group
    if is_protective_stop(order) and "protective" in columns:
        values["protective"] = 1
    if order.algo and "exec_algo" in columns:  # migration 054
        name = order.algo.get("name")
        if name:
            values["exec_algo"] = str(name)
        parent = order.algo.get("parent")
        if parent and "parent_client_id" in columns:
            values["parent_client_id"] = str(parent)
    return values


def is_protective_stop(order: Order) -> bool:
    """A stop order placed to protect a position (roadmap 19.10): its
    decision context names the ``stop`` trigger."""
    context = order.decision_context or {}
    return order.order_type in ("stop", "stop_limit") and context.get("trigger") == "stop"


def fill_live_values(fill: Fill, columns: frozenset[str]) -> dict[str, Any]:
    """The live fill columns (migration 028) set on ``fill``."""
    values: dict[str, Any] = {}
    if fill.broker_exec_id is not None and "broker_exec_id" in columns:
        values["broker_exec_id"] = fill.broker_exec_id
    if fill.fee_currency is not None and "fee_currency" in columns:
        values["fee_currency"] = fill.fee_currency
    if fill.fee_units and "fee_units" in columns:  # migration 177
        # a buy brings that much less than it filled, a sale takes that much more
        values["fee_units"] = fill.fee_units if fill.side == "buy" else -fill.fee_units
        values["fee_coin"] = fill.fee_coin
    return values


def utc_iso(ts: datetime) -> str:
    """A moment as the ledger stores it: UTC, to the second (REQ-EXEC-ORD-12).
    A broker's time may come in its own zone. One without a zone is UTC."""
    at = ts.replace(tzinfo=UTC) if ts.tzinfo is None else ts.astimezone(UTC)
    return at.isoformat(timespec="seconds")


_iso = utc_iso


# ---- startup check ----------------------------------------------------------------


@dataclass(frozen=True)
class StartupReconcile:
    """What :func:`startup_reconcile` found."""

    summary: ReconcileSummary
    #: Orders whose outcome is still open after reconciling (``unknown``
    #: ones, and protective stops that may have filled while Stonks was off,
    #: ``production.live.lost_stops``): nothing may be submitted.
    unresolved: tuple[str, ...] = ()

    @property
    def ok(self) -> bool:
        return not self.unresolved and not self.summary.failed_orders


def startup_reconcile(
    broker: Broker,
    state: SqliteState,
    *,
    portfolio_id: str = DEFAULT_PORTFOLIO_ID,
    clock: Clock = SYSTEM_CLOCK,
) -> StartupReconcile:
    """Reconcile the portfolio before a submit window opens: sync every open
    order (``unknown`` ones included) by client id, then report what is still
    unresolved. A protective stop the broker no longer knows while the book
    still holds its position counts too: its fill must be booked before
    anything is decided (REQ-EXEC-DOWN-5). The submit waits until :attr:`StartupReconcile.ok`."""
    summary = reconcile_orders(broker, state, now=clock.now(), portfolio_id=portfolio_id)
    from stonks.production.live.lost_stops import lost_stops

    unresolved = unknown_orders(state, portfolio_id)
    lost = lost_stops(state, portfolio_id, summary.unknown_orders, clock=clock)
    if lost:
        _log.warning("reconcile.stops_unaccounted", portfolio_id=portfolio_id, client_ids=lost)
    return StartupReconcile(
        summary=summary,
        unresolved=(*unresolved, *(c for c in lost if c not in unresolved)),
    )
