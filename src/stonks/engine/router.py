"""The intraday router: orders in, acknowledgements out (roadmap 21.2.3).

The decision step (21.2.2, ``engine/step.py``) builds a book's orders on a
bar close and hands them to an :class:`OrderRouter`. The router is the only
part of the engine that talks to a broker. One router serves one book (one
portfolio and its broker).

The interface the step calls::

    acks = router.route(orders)   # Sequence[Order] -> tuple[RouteAck, ...]

One :class:`RouteAck` per order, in order. ``route`` never raises for one
order, and it never fills: fills arrive on a later event. ``ack.accepted``
says whether the order is at the broker. The step reads nothing else.

:class:`IntradayRouter` does the work, the same way for the simulated
intraday broker (``engine/sim_broker.py``) and for IBKR:

- **Before trading** :meth:`IntradayRouter.start` runs the startup
  reconciliation (``execution.reconcile.startup_reconcile``) and
  ``require_reconciled``. Until it passes, every order is ``held``.
- **Day orders.** Every order goes out as a day order
  (:func:`as_day_order`): no time in force means ``day``. The opening
  auction and good till cancelled are refused, since an intraday book ends
  with the session. The IBKR adapter checks the same rule again
  (``IbkrBroker(intraday=True)``).
- **The state machine** (``execution.order_state``). The row is committed
  ``pending`` before the broker sees the order, then ``submitted``, then
  synced with the broker by client id. A rejection ends it ``rejected``. A
  submit with no answer is ``unknown``: nothing more is sent for that
  ticker until reconciliation settles it, while other tickers still trade.
  A client id already in the ledger is ``known`` and never sent twice.
  An order is ``held`` while another send of the portfolio runs, or when
  a halt came into force since the step decided.
- **One working order per ticker at a real broker** (``hold_working``).
  The step decides from what the book holds, and an order still working
  at the broker is not held yet, so the next bar would decide the same
  trade again under a new client id and stack a second order on the
  first. A ticker with a working order of the book is ``held`` until that
  order settles. The simulated broker keeps the backtest's model (a
  deferred rest carries next to new orders), so it is not held there.
- **The price band** (``collar``, REQ-ADV-ROUTER-7). Just before an order is
  sent it goes through the ``price_band`` risk rule
  (:class:`~stonks.engine.price_collar.PriceCollar`): a market order
  leaves as a limit near the last bar close and a limit is only tightened.
  An opening order the rule refuses, or one the rule could not check, is
  ``rejected``. A closing order always goes out, and a flatten order goes
  as the session built it. The broker's own collar
  (IBKR) stays behind it.
- **Flatten attempts** (:meth:`IntradayRouter.flatten_attempt`). The step
  asks for the same flatten order on every bar of the window under the
  day's id. The first goes out under that id. After that, a working
  attempt is cancelled and, once the broker confirms it ended, the next
  attempt goes out under ``<id>.rN`` at the fresh price (a market order in
  the last minute), less what filled while it was cancelled. An attempt
  that was refused or ended is simply followed by the next one. An attempt
  in an unknown state waits for reconciliation.
- **Per event** :meth:`IntradayRouter.on_bar_close` lets the simulated
  broker fill its working orders against the new bars (next-bar fills, P21),
  then reconciles the book's open orders through
  ``execution.reconcile.reconcile_orders``. Both brokers report executions
  and order state, so fills are booked once per execution id, with fees.

Register the router on the :class:`~stonks.engine.driver.EventDriver` at
:data:`ROUTER_PRIORITY`, before the step, so a bar fills the orders of the
previous close before anything new is decided on it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import UTC, timedelta
from typing import Literal, Protocol, runtime_checkable

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.protocols import Broker
from stonks.core.types import Order, TimeInForce
from stonks.engine.driver import BarClose
from stonks.engine.order_words import RejectedOrder, ended_words, refused_words
from stonks.engine.recovery import record_owner
from stonks.execution.brokers.base import (
    ExecutionSource,
    OrderCanceller,
    OrderRejectedError,
    OrderState,
    OrderStateSource,
)
from stonks.execution.order_state import (
    TERMINAL,
    ReconciliationPendingError,
    current_state,
    require_reconciled,
    unknown_orders,
)
from stonks.execution.reconcile import (
    NON_TERMINAL_STATUSES,
    ReconcileSummary,
    StartupReconcile,
    reconcile_order,
    reconcile_orders,
    startup_reconcile,
)
from stonks.execution.send import send_one
from stonks.logging import get_logger
from stonks.production.ledger import ledger_filter
from stonks.store.state import SqliteState

_log = get_logger("stonks.engine.router")

#: Driver priority of the router: after the session gates, before the step.
ROUTER_PRIORITY = -10
#: How long an order of an intraday book can still be working (a day order).
WORKING_WINDOW = timedelta(days=1)
#: How long one order waits for another sender of the portfolio (seconds).
#: A bar close never waits long: a held order is decided again on the next bar.
ROUTE_WAIT_SECONDS = 1.0
#: Times in force an intraday book may use: orders that end with the session.
INTRADAY_TIFS: frozenset[TimeInForce] = frozenset({"day", "ioc"})

#: The separator of a flatten attempt's number in its client id.
_RETRY = ".r"
_DUST = 1e-9

RouteStatus = Literal["sent", "known", "rejected", "unknown", "held"]


@dataclass(frozen=True)
class RouteAck:
    """What happened to one routed order.

    ``status``: ``sent`` (at the broker now), ``known`` (the client id was
    routed before, nothing sent again), ``rejected`` (refused by the router
    or the broker), ``unknown`` (sent with no answer, settled by
    reconciliation) or ``held`` (not sent: the router is not started or the
    ticker waits for reconciliation). ``state`` is the order's state in the
    ledger afterwards (``None`` when no row was written)."""

    client_id: str
    ticker: str
    status: RouteStatus
    state: OrderState | None
    reason: str | None = None

    @property
    def accepted(self) -> bool:
        """Whether the order is at the broker."""
        return self.status in ("sent", "known")


@runtime_checkable
class OrderRouter(Protocol):
    """The interface the decision step calls. See the module doc."""

    def route(self, orders: Sequence[Order]) -> tuple[RouteAck, ...]: ...


def as_day_order(order: Order) -> Order:
    """``order`` as an intraday day order: no time in force becomes
    ``day``. Raises ``OrderRejectedError`` for one that would outlive the
    session (``opg``, ``gtc``)."""
    tif = order.time_in_force or "day"
    if tif not in INTRADAY_TIFS:
        raise OrderRejectedError(
            f"{order.client_id}: an intraday book sends day orders only, not {tif}"
        )
    return order if order.time_in_force == tif else replace(order, time_in_force=tif)


class IntradayRouter:
    """Routes one book's orders. See the module doc."""

    name = "router"

    def __init__(
        self,
        broker: Broker,
        state: SqliteState,
        *,
        portfolio_id: str = DEFAULT_PORTFOLIO_ID,
        clock: Clock = SYSTEM_CLOCK,
        hold_working: bool = False,
        on_reject: Callable[[RejectedOrder], object] | None = None,
        collar: Callable[[Order], Order] | None = None,
    ) -> None:
        if not isinstance(broker, OrderStateSource):
            raise TypeError("the intraday router needs a broker that looks orders up by client id")
        self.broker = broker
        self.state = state
        self.portfolio_id = portfolio_id
        self.clock = clock
        self.hold_working = hold_working
        #: Hears each order the broker refused, once (the owner's alert).
        self.on_reject = on_reject
        #: The price band: the order to send, or ``OrderRejectedError``.
        self.collar = collar
        self.ready = False
        self.last_reconcile: ReconcileSummary | None = None
        self._log = _log.bind(portfolio_id=portfolio_id)

    # ---- lifecycle --------------------------------------------------------------------

    def start(self) -> StartupReconcile:
        """Reconcile every open order, then open the router. Raises
        ``ReconciliationPendingError`` while an order stays ``unknown``."""
        self.ready = False
        startup = startup_reconcile(
            self.broker, self.state, portfolio_id=self.portfolio_id, clock=self.clock
        )
        require_reconciled(self.state, self.portfolio_id)
        if startup.unresolved:
            # a protective stop may have filled while Stonks was off
            raise ReconciliationPendingError(startup.unresolved)
        self.ready = True
        self.last_reconcile = startup.summary
        self._log.info("router.started", failed=len(startup.summary.failed_orders))
        return startup

    # ---- the interface ---------------------------------------------------------------

    def route(
        self, orders: Sequence[Order], *, owners: Mapping[str, str] | None = None
    ) -> tuple[RouteAck, ...]:
        """Route ``orders``. ``owners``: the strategy behind a client id
        whose ``strategy_id`` is not in the registry (a catalog strategy, a
        flatten order). It is stored in ``orders.strategy_owner`` with the
        order row, so a restart reads it from the ledger (REQ-ADV-PROC-8)."""
        if not orders:
            return ()
        if not self.ready:
            reason = "the router is not started: run start() to reconcile first"
            return tuple(RouteAck(o.client_id, o.ticker, "held", None, reason) for o in orders)
        held = self._unknown_tickers()
        working = self._working_tickers() if self.hold_working else set()
        acks: list[RouteAck] = []
        for order in orders:
            ack = self._route_one(order, held, working, (owners or {}).get(order.client_id))
            if ack.status == "unknown":
                held.add(order.ticker)
            acks.append(ack)
        return tuple(acks)

    def on_bar_close(self, event: BarClose) -> ReconcileSummary:
        """Fill simulated orders against the new bars, then reconcile the
        book's open orders."""
        fill_on_bar = getattr(self.broker, "on_bar_close", None)
        if callable(fill_on_bar):
            fill_on_bar(event)
        if not self._has_open_orders():
            summary = ReconcileSummary()
        else:
            open_before = self._open_ids()
            summary = reconcile_orders(
                self.broker, self.state, now=self.clock.now(), portfolio_id=self.portfolio_id
            )
            self._explain_ended(open_before)
        self.last_reconcile = summary
        return summary

    def flatten_attempt(self, order: Order) -> Order | None:
        """The attempt of the flatten ``order`` (under the day's client id)
        to send now, or ``None`` to send nothing on this bar. Never raises."""
        base = order.client_id
        tries = self._attempts(base)
        if not tries:
            return order
        n, last = tries[-1]
        try:
            extra = self._end_attempt(last)
        except Exception as exc:
            self._log.warning("router.flatten_cancel_failed", client_id=last, error=str(exc))
            return None
        if extra is None:
            return None
        quantity = order.quantity - extra
        if quantity <= _DUST:
            return None
        self._log.info("router.flatten_retry", client_id=base, attempt=n + 1)
        return replace(order, client_id=f"{base}{_RETRY}{n + 1}", quantity=quantity)

    def _attempts(self, base: str) -> list[tuple[int, str]]:
        """The attempts of the flatten ``base`` in the ledger, in order."""
        prefix = f"{base}{_RETRY}"
        rows = self.state.sql(
            "SELECT client_id FROM orders WHERE client_id = ? OR substr(client_id, 1, ?) = ?",
            [base, len(prefix), prefix],
        )
        out: list[tuple[int, str]] = []
        for row in rows:
            cid = str(row["client_id"])
            if cid == base:
                out.append((1, cid))
            elif cid[len(prefix) :].isdigit():
                out.append((int(cid[len(prefix) :]), cid))
        return sorted(out)

    def _end_attempt(self, client_id: str) -> float | None:
        """End the attempt ``client_id``: the shares it filled that the
        ledger had not booked when the step decided (so the step's position
        did not have them), or ``None`` while it may still fill (unknown,
        or a cancel the broker has not confirmed yet)."""
        current = current_state(self.state, client_id)
        if current is None or current in TERMINAL:
            return 0.0
        if current == "unknown" or not isinstance(self.broker, OrderCanceller):
            return None
        booked = self.state.sql(
            "SELECT COALESCE(SUM(quantity), 0) AS qty FROM fills WHERE order_client_id = ?",
            [client_id],
        )[0]["qty"]
        self.broker.cancel_order(client_id)
        reconcile_order(
            self.broker,
            self.state,
            client_id,
            now=self.clock.now(),
            reject_unknown=False,
            book_fill=not isinstance(self.broker, ExecutionSource),
        )
        if current_state(self.state, client_id) not in TERMINAL:
            return None
        seen = self.broker.get_order_state(client_id)
        filled = float(seen.filled_quantity) if seen is not None else 0.0
        return max(filled - float(booked), 0.0)

    # ---- internals -------------------------------------------------------------------

    def _route_one(
        self, order: Order, held: set[str], working: set[str], owner: str | None = None
    ) -> RouteAck:
        cid = order.client_id
        existing = current_state(self.state, cid)
        if existing is not None:
            return RouteAck(cid, order.ticker, "known", existing)
        if order.ticker in held:
            reason = f"{order.ticker} has an order in an unknown state: reconcile first"
            return RouteAck(cid, order.ticker, "held", None, reason)
        if order.ticker in working:
            reason = f"{order.ticker} has an order still working at the broker"
            return RouteAck(cid, order.ticker, "held", None, reason)
        try:
            order = as_day_order(order)
        except OrderRejectedError as exc:
            return RouteAck(cid, order.ticker, "rejected", None, str(exc))
        if order.decided_at is None:
            order = replace(order, decided_at=self.clock.now())
        refused: OrderRejectedError | None = None
        if self.collar is not None:
            try:
                order = self.collar(order)
            except OrderRejectedError as exc:
                refused = exc  # on the ledger and to the owner, as a broker's refusal
        ready = order

        def deliver() -> None:
            if refused is not None:
                raise refused
            self.broker.place_order(ready)

        def words(exc: Exception) -> str:
            return refused_words(ready.side, ready.ticker, str(exc))

        result = send_one(
            self.state,
            self.broker,
            ready,
            portfolio_id=self.portfolio_id,
            clock=self.clock,
            deliver=deliver,
            halts_on=self.clock.now().astimezone(UTC).date(),
            wait=ROUTE_WAIT_SECONDS,
            # an intraday book ends the day flat: a close goes out anyway
            without_lock=ready.position_effect == "close",
            on_claim=lambda: record_owner(self.state, cid, ready.strategy_id or owner),
            reject_words=words,
        )
        if result.outcome == "rejected":
            reason = words(OrderRejectedError(result.reason or ""))
            self._heard_reject(RejectedOrder(cid, ready.side, ready.ticker, reason))
            return RouteAck(cid, ready.ticker, "rejected", "rejected", result.reason)
        if result.outcome == "unknown":
            # nothing more is sent for this ticker until reconciliation settles it
            return RouteAck(cid, ready.ticker, "unknown", "unknown", result.reason)
        if result.held:
            return RouteAck(cid, ready.ticker, "held", None, result.reason)
        if result.outcome == "known":
            return RouteAck(cid, ready.ticker, "known", current_state(self.state, cid))
        self._explain_ended([cid])
        return RouteAck(cid, order.ticker, "sent", current_state(self.state, cid))

    def _unknown_tickers(self) -> set[str]:
        ids = unknown_orders(self.state, self.portfolio_id)
        if not ids:
            return set()
        marks = ",".join("?" for _ in ids)
        rows = self.state.sql(f"SELECT DISTINCT ticker FROM orders WHERE client_id IN ({marks})",
                              list(ids))  # fmt: skip
        return {r["ticker"] for r in rows}

    def _working_tickers(self) -> set[str]:
        """Tickers with a non-terminal order of the book, taken before the
        batch is sent (both legs of an order that crosses zero go out).
        Only orders of the last day count: an intraday day order cannot
        work longer, so a row a failed reconcile left open never holds a
        ticker for good."""
        where, params = ledger_filter(self.state, "orders", self.portfolio_id)
        marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
        since = (self.clock.now() - WORKING_WINDOW).astimezone(UTC).isoformat(timespec="seconds")
        rows = self.state.sql(
            f"SELECT DISTINCT ticker FROM orders WHERE status IN ({marks}) AND {where}"
            " AND created_at >= ?",
            [*NON_TERMINAL_STATUSES, *params, since],
        )
        return {r["ticker"] for r in rows}

    def _has_open_orders(self) -> bool:
        where, params = ledger_filter(self.state, "orders", self.portfolio_id)
        marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
        rows = self.state.sql(
            f"SELECT 1 FROM orders WHERE status IN ({marks}) AND {where} LIMIT 1",
            [*NON_TERMINAL_STATUSES, *params],
        )
        return bool(rows)

    def _open_ids(self) -> list[str]:
        where, params = ledger_filter(self.state, "orders", self.portfolio_id)
        marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
        rows = self.state.sql(
            f"SELECT client_id FROM orders WHERE status IN ({marks}) AND {where}",
            [*NON_TERMINAL_STATUSES, *params],
        )
        return [r["client_id"] for r in rows]

    def _explain_ended(self, client_ids: Sequence[str]) -> None:
        """Say in plain words why each of ``client_ids`` the broker just
        refused, cancelled or let expire ended (REQ-ADV-ROUTER-9)."""
        if not client_ids:
            return
        marks = ",".join("?" for _ in client_ids)
        rows = self.state.sql(
            f"SELECT client_id, side, ticker, status_reason FROM orders WHERE client_id IN ({marks})"
            " AND status IN ('cancelled', 'rejected')",
            list(client_ids),
        )
        for r in rows:
            ended = current_state(self.state, r["client_id"])
            reason = r["status_reason"]
            if not reason:
                reason = ended_words(r["side"], r["ticker"], ended) if ended else None
                if reason is None:
                    continue
                self.state.execute(
                    "UPDATE orders SET status_reason = ? WHERE client_id = ?",
                    [reason, r["client_id"]],
                )
            if ended == "rejected":
                self._heard_reject(RejectedOrder(r["client_id"], r["side"], r["ticker"], reason))

    def _heard_reject(self, order: RejectedOrder) -> None:
        if self.on_reject is None:
            return
        try:
            self.on_reject(order)
        except Exception as exc:  # telling the owner never stops the book
            self._log.warning("router.reject_listener_failed", error=str(exc))
