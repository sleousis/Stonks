"""Parent orders Stonks works as child slices (roadmap 23.16).

At a broker that does not run an algo itself (``NativeAlgoBroker``), a
TWAP or VWAP ticket becomes a **parent** in ``algo_parents`` and its
planned **child slices** in ``algo_slices`` (SQLite 054). The parent never
reaches the broker. Each child is an ordinary order: client id
``<parent>.sNN``, the parent's side, type, limit and decision, a day order,
``orders.parent_client_id`` set. So the order state machine,
reconciliation, the submit gate and TCA see real orders only.

The ``algo_slices`` job (:func:`work_parents`, every few minutes) for each
working parent:

1. reconciles the children already sent;
2. stops a parent a halt covers (a halt of new orders every parent, a halt
   of buys the parents that open or grow a position): its planned slices
   are skipped, its working children cancelled, and it ends ``cancelled``
   with the reason ``stopped by halt`` and what it filled
   (REQ-EXEC-ALGO-10). The kill switch stops them the same way the moment
   it is engaged (:func:`stop_parents`). A strategy stopped in the
   portfolio (REQ-PORT-HALT-23), or no longer trading there (its follow
   paused or turned off, the strategy retired), stops its parents that
   open or grow, and its exits go on, as at submit (REQ-EXEC-TKT-6).
   :func:`stop_strategy_parents` does it the moment the stop is made;
3. sends each planned slice whose time has come, unless the book stopped
   (a paused portfolio or a disabled owner holds the slice) or an order for
   the same share has no answer from the broker yet (REQ-LEAD-BRK-4: the
   slice waits for the pass that settles it);
4. skips the planned slices still unsent at the window end;
5. moves the parent to the state its children add up to
   (:func:`parent_state_of`), through the same :data:`TRANSITIONS`.

```
accepted --first fill--> partially_filled --all filled--> filled
    |                         |
    +-----all slices done-----+--> expired (some or nothing filled)
    +--> rejected (every child refused)   cancelled (cancel_parent)
```

A child's own unfilled rest is not sent again: each slice is a day order
that works until it fills or the day ends.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal, cast

from stonks.core.clock import SYSTEM_CLOCK, Clock, today
from stonks.core.protocols import Broker
from stonks.core.types import Order
from stonks.execution.algos.base import ChildSlice, get_algo, window_of
from stonks.execution.brokers.base import (
    ExecutionSource,
    OrderCanceller,
    OrderRejectedError,
    OrderState,
    OrderStateSource,
    close_broker,
)
from stonks.execution.order_state import (
    TERMINAL,
    can_transition,
    mark_unknown,
    unknown_tickers,
    write_state,
)
from stonks.execution.reconcile import reconcile_order, reconcile_orders
from stonks.execution.refusals import rejection_words
from stonks.logging import get_logger
from stonks.production.halts import active_halts
from stonks.store.state import SqliteState

_log = get_logger("stonks.production.algo_slices")

_EPS = 1e-9
#: Parent states that are still working.
OPEN_PARENT_STATES: tuple[OrderState, ...] = ("accepted", "partially_filled")

SliceStatus = Literal["planned", "sent", "skipped"]

#: How a parent a halt stopped starts its ``state_reason``.
HALT_STOP_REASON = "stopped by halt"
#: How a parent a strategy stop stopped starts its ``state_reason``.
STRATEGY_STOP_REASON = "stopped by strategy stop"
#: How a parent whose follow stopped trading (paused, turned off, strategy
#: retired) starts its ``state_reason``.
NOT_TRADING_REASON = "stopped: strategy not trading here"


def parents_recorded(state: SqliteState) -> bool:
    """Whether the state DB has the parent tables (migration 054)."""
    return bool(
        state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'algo_parents'")
    )


def is_parent(state: SqliteState, client_id: str) -> bool:
    if not parents_recorded(state):
        return False
    return bool(state.sql("SELECT 1 FROM algo_parents WHERE client_id = ?", [client_id]))


def open_parent_count(state: SqliteState) -> int:
    if not parents_recorded(state):
        return 0
    marks = ",".join("?" for _ in OPEN_PARENT_STATES)
    rows = state.sql(
        f"SELECT COUNT(*) FROM algo_parents WHERE state IN ({marks})", list(OPEN_PARENT_STATES)
    )
    return int(rows[0][0])


def has_working_parents(state: SqliteState, portfolio_id: str) -> bool:
    """Whether ``portfolio_id`` has a parent whose slices still go out."""
    if not parents_recorded(state):
        return False
    marks = ",".join("?" for _ in OPEN_PARENT_STATES)
    return bool(
        state.sql(
            f"SELECT 1 FROM algo_parents WHERE portfolio_id = ? AND state IN ({marks}) LIMIT 1",
            [portfolio_id, *OPEN_PARENT_STATES],
        )
    )


def child_client_id(parent_client_id: str, seq: int) -> str:
    return f"{parent_client_id}.s{seq:02d}"


def child_order(parent: Order, piece: ChildSlice) -> Order:
    """The order of one slice: the parent's, for the slice's quantity, a
    day order, tagged with its parent."""
    algo = dict(parent.algo or {})
    return replace(
        parent,
        client_id=child_client_id(parent.client_id, piece.seq),
        quantity=float(piece.quantity),
        time_in_force="day",
        algo={"name": algo.get("name"), "parent": parent.client_id},
    )


def start_parent(
    state: SqliteState,
    order: Order,
    *,
    portfolio_id: str,
    ticket_id: str | None,
    now: datetime,
) -> list[ChildSlice]:
    """Record ``order`` (its algo resolved with a window) as a parent with
    its planned slices. Returns the slices. Raises ``ValueError`` when the
    algo has no window or the order is below one share."""
    spec = order.algo or {}
    window = window_of(spec)
    if window is None:
        raise ValueError(f"{order.client_id}: a sliced algo needs a window")
    shares = math.floor(order.quantity + _EPS)
    if shares < 1:
        raise ValueError(f"{order.client_id}: {order.quantity} is below one share")
    algo = get_algo(str(spec["name"]))
    pieces = algo.slices(shares, algo.validate(spec.get("params")), window)
    stamp = now.isoformat(timespec="seconds")
    parent = replace(order, quantity=float(shares))
    with state.transaction():
        state.execute(
            "INSERT INTO algo_parents (client_id, portfolio_id, ticket_id, ticker, side,"
            " quantity, algo, order_json, window_start, window_end, state, created_at,"
            " updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)",
            [
                order.client_id,
                portfolio_id,
                ticket_id,
                order.ticker,
                order.side,
                float(shares),
                algo.name,
                _order_json(parent),
                window.as_dict()["start"],
                window.as_dict()["end"],
                stamp,
                stamp,
            ],
        )
        for piece in pieces:
            state.execute(
                "INSERT INTO algo_slices (parent_client_id, seq, child_client_id, quantity,"
                " send_after) VALUES (?, ?, ?, ?, ?)",
                [
                    order.client_id,
                    piece.seq,
                    child_client_id(order.client_id, piece.seq),
                    float(piece.quantity),
                    piece.send_after.isoformat(timespec="seconds"),
                ],
            )
    _log.info(
        "algo_slices.parent_started", client_id=order.client_id, algo=algo.name, slices=len(pieces)
    )
    return pieces


def _order_json(order: Order) -> str:
    from stonks.production.tickets import order_to_json

    return order_to_json(order)


def parent_order(state: SqliteState, client_id: str) -> Order:
    from stonks.production.tickets import order_from_json

    rows = state.sql("SELECT order_json FROM algo_parents WHERE client_id = ?", [client_id])
    if not rows:
        raise LookupError(f"no parent order {client_id!r}")
    return order_from_json(rows[0]["order_json"])


# ---- the parent's state ------------------------------------------------------------


def parent_state_of(
    total: float,
    filled: float,
    slice_statuses: Sequence[str],
    child_states: Sequence[str | None],
    *,
    cancelled: bool = False,
) -> OrderState:
    """What the children add up to (see the module doc). ``child_states``
    holds the fine state of each sent child. ``cancelled``: a person or the
    kill switch stopped the parent."""
    if filled >= total - _EPS:
        return "filled"
    working = any(s == "planned" for s in slice_statuses) or any(
        s is not None and s not in TERMINAL for s in child_states
    )
    if working:
        return "partially_filled" if filled > _EPS else "accepted"
    if cancelled:
        return "cancelled"
    if filled > _EPS:
        return "expired"
    sent = [s for s in child_states if s is not None]
    if sent and all(s == "rejected" for s in sent):
        return "rejected"
    if any(s == "cancelled" for s in sent):
        return "cancelled"
    return "expired"


@dataclass(frozen=True)
class ParentView:
    """One parent with its slices, for reads and the console."""

    client_id: str
    portfolio_id: str
    ticker: str
    side: str
    quantity: float
    filled: float
    algo: str
    state: str
    window_start: datetime
    window_end: datetime
    slices: tuple[dict[str, Any], ...]
    #: Why it stopped: a person's cancel or ``stopped by halt: ...``.
    state_reason: str | None = None

    @property
    def unfilled(self) -> float:
        """What it will no longer fill once it stopped, or still has to."""
        return max(self.quantity - self.filled, 0.0)


def _children(state: SqliteState, parent_client_id: str) -> list[Any]:
    return state.sql(
        "SELECT s.seq, s.child_client_id, s.quantity, s.send_after, s.status, s.status_reason,"
        " o.state AS child_state, o.status AS child_status,"
        " (SELECT COALESCE(SUM(f.quantity), 0) FROM fills f"
        "  WHERE f.order_client_id = s.child_client_id) AS filled"
        " FROM algo_slices s LEFT JOIN orders o ON o.client_id = s.child_client_id"
        " WHERE s.parent_client_id = ? ORDER BY s.seq",
        [parent_client_id],
    )


def get_parent(state: SqliteState, client_id: str) -> ParentView:
    rows = state.sql("SELECT * FROM algo_parents WHERE client_id = ?", [client_id])
    if not rows:
        raise LookupError(f"no parent order {client_id!r}")
    return _view(state, rows[0])


def list_parents(state: SqliteState, portfolio_ids: Sequence[str]) -> list[ParentView]:
    """Parents of ``portfolio_ids``, newest first."""
    if not portfolio_ids or not parents_recorded(state):
        return []
    marks = ",".join("?" for _ in portfolio_ids)
    rows = state.sql(
        f"SELECT * FROM algo_parents WHERE portfolio_id IN ({marks})"
        " ORDER BY created_at DESC, client_id",
        list(portfolio_ids),
    )
    return [_view(state, r) for r in rows]


def _view(state: SqliteState, row: Any) -> ParentView:
    children = _children(state, row["client_id"])
    return ParentView(
        client_id=row["client_id"],
        portfolio_id=row["portfolio_id"],
        ticker=row["ticker"],
        side=row["side"],
        quantity=float(row["quantity"]),
        filled=sum(float(c["filled"]) for c in children),
        algo=row["algo"],
        state=row["state"],
        window_start=datetime.fromisoformat(row["window_start"]),
        window_end=datetime.fromisoformat(row["window_end"]),
        state_reason=row["state_reason"],
        slices=tuple(
            {
                "seq": int(c["seq"]),
                "client_id": c["child_client_id"],
                "quantity": float(c["quantity"]),
                "send_after": c["send_after"],
                "status": c["status"],
                "status_reason": c["status_reason"],
                "order_state": c["child_state"] or c["child_status"],
                "filled": float(c["filled"]),
            }
            for c in children
        ),
    )


def settle_parent(
    state: SqliteState, client_id: str, now: datetime, *, cancelled: bool = False
) -> OrderState:
    """Move the parent to the state its children add up to. Returns it."""
    row = state.sql("SELECT quantity, state FROM algo_parents WHERE client_id = ?", [client_id])[0]
    current: OrderState = row["state"]
    children = _children(state, client_id)
    filled = sum(float(c["filled"]) for c in children)
    target = parent_state_of(
        float(row["quantity"]),
        filled,
        [c["status"] for c in children],
        [(c["child_state"] or c["child_status"]) if c["status"] == "sent" else None
         for c in children],
        cancelled=cancelled,
    )  # fmt: skip
    if target == current:
        return current
    if not can_transition(current, target):
        _log.warning(
            "algo_slices.illegal_transition", client_id=client_id, current=current, target=target
        )
        return current
    state.execute(
        "UPDATE algo_parents SET state = ?, updated_at = ? WHERE client_id = ? AND state = ?",
        [target, now.isoformat(timespec="seconds"), client_id, current],
    )
    _log.info("algo_slices.parent_state", client_id=client_id, state=target)
    return target


# ---- sending the children ----------------------------------------------------------


@dataclass(frozen=True)
class PortfolioSliceRun:
    portfolio_id: str
    sent: int = 0
    failed: int = 0
    held: int = 0
    skipped: int = 0
    error: str | None = None


@dataclass(frozen=True)
class SliceRun:
    portfolios: tuple[PortfolioSliceRun, ...] = ()

    @property
    def sent(self) -> int:
        return sum(p.sent for p in self.portfolios)

    @property
    def failed(self) -> int:
        return sum(p.failed for p in self.portfolios)

    @property
    def errors(self) -> int:
        return sum(1 for p in self.portfolios if p.error)

    def detail(self) -> dict[str, Any]:
        return {
            "portfolios": len(self.portfolios),
            "sent": self.sent,
            "failed": self.failed,
            "held": sum(p.held for p in self.portfolios),
            "skipped": sum(p.skipped for p in self.portfolios),
            "errors": [f"{p.portfolio_id}: {p.error}" for p in self.portfolios if p.error],
        }


def work_parents(
    state: SqliteState,
    open_broker: Callable[[str], Broker],
    *,
    clock: Clock = SYSTEM_CLOCK,
    portfolio_id: str | None = None,
) -> SliceRun:
    """One pass over every working parent (of ``portfolio_id`` when
    given). Never raises for one portfolio's broker."""
    if not parents_recorded(state):
        return SliceRun()
    marks = ",".join("?" for _ in OPEN_PARENT_STATES)
    sql = f"SELECT client_id, portfolio_id FROM algo_parents WHERE state IN ({marks})"
    params: list[Any] = list(OPEN_PARENT_STATES)
    if portfolio_id is not None:
        sql += " AND portfolio_id = ?"
        params.append(portfolio_id)
    by_portfolio: dict[str, list[str]] = {}
    for row in state.sql(sql + " ORDER BY created_at, client_id", params):
        by_portfolio.setdefault(row["portfolio_id"], []).append(row["client_id"])
    runs = [
        _work_portfolio(state, pid, cids, open_broker, clock) for pid, cids in by_portfolio.items()
    ]
    result = SliceRun(portfolios=tuple(runs))
    _log.info("algo_slices.done", **{k: v for k, v in result.detail().items() if k != "errors"})
    return result


def _work_portfolio(
    state: SqliteState,
    portfolio_id: str,
    parents: list[str],
    open_broker: Callable[[str], Broker],
    clock: Clock,
) -> PortfolioSliceRun:
    log = _log.bind(portfolio_id=portfolio_id)
    try:
        broker = open_broker(portfolio_id)
    except Exception as exc:
        log.warning("algo_slices.broker_unavailable", error=str(exc))
        return PortfolioSliceRun(portfolio_id, error=f"{type(exc).__name__}: {exc}")
    try:
        return _work_with(state, portfolio_id, parents, broker, clock)
    finally:
        # one session per pass: the job runs every few minutes
        close_broker(broker)


def _work_with(
    state: SqliteState,
    portfolio_id: str,
    parents: list[str],
    broker: Broker,
    clock: Clock,
) -> PortfolioSliceRun:
    from stonks.production.strategy_stops import stopped_strategies
    from stonks.production.submit import _running_strategies

    now = clock.now()
    _reconcile_children(state, broker, portfolio_id, parents, now)
    running, stop_all, stop_buys = _halted(state, portfolio_id, clock)
    stopped = stopped_strategies(state, [portfolio_id])
    trading = _running_strategies(state, portfolio_id)
    sent = failed = held = skipped = 0
    for cid in parents:
        parent = parent_order(state, cid)
        why = stop_all or (None if _reduces(parent) else stop_buys)
        why = why or _strategy_reason(parent, stopped, trading)
        if why is not None:
            held += _stop(state, broker, cid, why, clock)
            continue
        window = window_of(parent.algo or {})
        pieces = state.sql(
            "SELECT seq, quantity, send_after FROM algo_slices"
            " WHERE parent_client_id = ? AND status = 'planned' ORDER BY seq",
            [cid],
        )
        for piece in pieces:
            due = datetime.fromisoformat(piece["send_after"])
            if window is not None and now >= window.end:
                _set_slice(
                    state, cid, int(piece["seq"]), "skipped", now, "not sent by the window end"
                )
                skipped += 1
                continue
            if now < due:
                continue
            # read before each send: a slice of this pass may have gone unknown
            if not running or parent.ticker in unknown_tickers(state, portfolio_id):
                held += 1
                continue
            child = child_order(parent, ChildSlice(int(piece["seq"]), int(piece["quantity"]), due))
            outcome = send_child(state, broker, child, portfolio_id=portfolio_id, clock=clock)
            _set_slice(state, cid, int(piece["seq"]), "sent", now, None if outcome else "refused")
            sent += outcome
            failed += not outcome
        settle_parent(state, cid, clock.now(), cancelled=_stopped(state, cid))
    return PortfolioSliceRun(portfolio_id, sent=sent, failed=failed, held=held, skipped=skipped)


def _set_slice(
    state: SqliteState,
    parent: str,
    seq: int,
    status: SliceStatus,
    now: datetime,
    reason: str | None,
) -> None:
    state.execute(
        "UPDATE algo_slices SET status = ?, status_reason = ?,"
        " sent_at = CASE WHEN ? = 'sent' THEN ? ELSE sent_at END"
        " WHERE parent_client_id = ? AND seq = ? AND status = 'planned'",
        [status, reason, status, now.isoformat(timespec="seconds"), parent, seq],
    )


def _reduces(order: Order) -> bool:
    if order.position_effect is not None:
        return order.position_effect == "close"
    return order.side == "sell"


def _halted(
    state: SqliteState, portfolio_id: str, clock: Clock
) -> tuple[bool, str | None, str | None]:
    """(the book runs, why every parent stops, why the parents that open
    or grow stop). A reason is ``None`` while no such halt is in force."""
    rows = state.sql(
        "SELECT p.owner_id, p.status AS portfolio_status, u.status AS user_status"
        " FROM portfolios p LEFT JOIN users u ON u.id = p.owner_id WHERE p.id = ?",
        [portfolio_id],
    )
    if not rows:
        return False, None, None
    row = rows[0]
    running = row["portfolio_status"] == "active" and row["user_status"] in (None, "active")
    halts = active_halts(state, today(clock), portfolio_id=portfolio_id, user_id=row["owner_id"])
    return (
        running,
        _halt_words([h for h in halts if h.halt == "all"]),
        _halt_words([h for h in halts if h.halt == "buys"]),
    )


def _strategy_reason(
    parent: Order, stopped: set[str], trading: set[str] | None = None
) -> str | None:
    """Why ``parent``'s strategy stops it, or ``None``: the strategy is in
    ``stopped``, or is not one of the ``trading`` ones (when given). Only a
    parent that opens or grows stops, its exits go on (P28)."""
    sid = parent.strategy_id
    if sid is None or _reduces(parent):
        return None
    if sid in stopped:
        return f"{STRATEGY_STOP_REASON}: {sid}"
    if trading is not None and sid not in trading:
        return f"{NOT_TRADING_REASON}: {sid}"
    return None


def _halt_words(halts: Sequence[Any]) -> str | None:
    if not halts:
        return None
    return f"{HALT_STOP_REASON}: " + "; ".join(f"{h.kind} ({h.target})" for h in halts)


def _stop(state: SqliteState, broker: object | None, client_id: str, why: str,
          clock: Clock) -> int:  # fmt: skip
    """Stop one parent for a halt or for its strategy. Returns how many
    planned slices it had."""
    planned = state.sql(
        "SELECT COUNT(*) FROM algo_slices WHERE parent_client_id = ? AND status = 'planned'",
        [client_id],
    )[0][0]
    cancel_parent(state, broker, client_id, reason=why, clock=clock)
    _log.warning("algo_slices.parent_stopped", client_id=client_id, reason=why)
    return int(planned)


def _stopped(state: SqliteState, client_id: str) -> bool:
    """A person or a halt stopped the parent (it has a ``state_reason``)."""
    rows = state.sql("SELECT state_reason FROM algo_parents WHERE client_id = ?", [client_id])
    return bool(rows and rows[0]["state_reason"])


def stop_parents(
    state: SqliteState,
    broker: object | None,
    portfolio_id: str,
    *,
    reason: str,
    buys_only: bool = False,
    clock: Clock = SYSTEM_CLOCK,
) -> list[str]:
    """Stop the working parents of ``portfolio_id`` a halt covers, now:
    every one, or with ``buys_only`` those that open or grow a position.
    With no ``broker`` (the gateway is down) their planned slices are still
    skipped, and their working children are cancelled with the other
    orders the kill switch queues. Returns the parents stopped."""
    if not parents_recorded(state):
        return []
    marks = ",".join("?" for _ in OPEN_PARENT_STATES)
    rows = state.sql(
        f"SELECT client_id FROM algo_parents WHERE portfolio_id = ? AND state IN ({marks})"
        " ORDER BY created_at, client_id",
        [portfolio_id, *OPEN_PARENT_STATES],
    )
    words = reason if reason.startswith(HALT_STOP_REASON) else f"{HALT_STOP_REASON}: {reason}"
    out: list[str] = []
    for row in rows:
        cid = row["client_id"]
        if buys_only and _reduces(parent_order(state, cid)):
            continue
        _stop(state, broker, cid, words, clock)
        out.append(cid)
    return out


def stop_strategy_parents(
    state: SqliteState,
    broker: object | None,
    portfolio_id: str,
    strategy_id: str,
    *,
    clock: Clock = SYSTEM_CLOCK,
) -> list[str]:
    """Stop the working parents of ``strategy_id`` in ``portfolio_id`` that
    open or grow a position, now (REQ-PORT-HALT-23): its exits go on. With
    no ``broker`` their planned slices are still skipped, and the worker
    reconciles their children on its next pass. Returns the parents stopped."""
    if not parents_recorded(state):
        return []
    marks = ",".join("?" for _ in OPEN_PARENT_STATES)
    rows = state.sql(
        f"SELECT client_id FROM algo_parents WHERE portfolio_id = ? AND state IN ({marks})"
        " ORDER BY created_at, client_id",
        [portfolio_id, *OPEN_PARENT_STATES],
    )
    out: list[str] = []
    for row in rows:
        cid = row["client_id"]
        why = _strategy_reason(parent_order(state, cid), {strategy_id})
        if why is None:
            continue
        _stop(state, broker, cid, why, clock)
        out.append(cid)
    return out


def _reconcile_children(
    state: SqliteState, broker: Broker, portfolio_id: str, parents: list[str], now: datetime
) -> None:
    if not parents:
        return
    if isinstance(broker, ExecutionSource) or not isinstance(broker, OrderStateSource):
        try:
            reconcile_orders(broker, state, now=now, portfolio_id=portfolio_id)
        except Exception as exc:
            _log.warning("algo_slices.reconcile_failed", error=str(exc))
        return
    marks = ",".join("?" for _ in parents)
    rows = state.sql(
        "SELECT s.child_client_id, o.state FROM algo_slices s JOIN orders o"
        " ON o.client_id = s.child_client_id"
        f" WHERE s.parent_client_id IN ({marks}) AND s.status = 'sent'"
        " AND o.status IN ('pending', 'partially_filled')",
        parents,
    )
    for row in rows:
        try:
            # one sent in an earlier pass with no answer holds the slices
            # after it, so it is settled here: found, or proven absent
            reconcile_order(
                broker,
                state,
                row["child_client_id"],
                now=now,
                reject_unknown=row["state"] == "unknown",
            )
        except Exception as exc:
            _log.warning(
                "algo_slices.child_reconcile_failed",
                client_id=row["child_client_id"],
                error=str(exc),
            )


def send_child(
    state: SqliteState, broker: Broker, child: Order, *, portfolio_id: str, clock: Clock
) -> bool:
    """Send one child order: committed ``pending``, sent, ``submitted``.
    A refusal marks it ``rejected``, no answer ``unknown`` (reconciliation
    settles it, it is never sent twice). Returns whether it went out."""
    from stonks.production.tick import _record_order

    cid = child.client_id
    if state.sql("SELECT 1 FROM orders WHERE client_id = ?", [cid]):
        return True  # sent before a crash: reconciliation follows it
    with state.transaction():
        _record_order(state, child, status="pending", portfolio_id=portfolio_id)
    try:
        broker.place_order(child)
    except OrderRejectedError as exc:
        _log.warning("algo_slices.child_rejected", client_id=cid, error=str(exc))
        write_state(state, cid, "rejected", reason=rejection_words(exc), clock=clock)
        return False
    except Exception as exc:
        _log.warning("algo_slices.child_no_answer", client_id=cid, error=str(exc))
        mark_unknown(state, cid, f"submit outcome unknown: {exc}"[:500], clock=clock)
        return True
    write_state(state, cid, "submitted", clock=clock)
    if isinstance(broker, OrderStateSource):
        try:
            reconcile_order(broker, state, cid, reject_unknown=False)
        except Exception as exc:
            _log.warning("algo_slices.child_sync_failed", client_id=cid, error=str(exc))
    return True


def cancel_parent(
    state: SqliteState, broker: object | None, client_id: str, *, reason: str, clock: Clock
) -> OrderState:
    """Stop working a parent: planned slices are skipped and open children
    cancelled at the broker. Returns the parent's state after."""
    with state.transaction():
        state.execute(
            "UPDATE algo_slices SET status = 'skipped', status_reason = ?"
            " WHERE parent_client_id = ? AND status = 'planned'",
            [reason[:500], client_id],
        )
        state.execute(
            "UPDATE algo_parents SET state_reason = ? WHERE client_id = ?",
            [reason[:500], client_id],
        )
    if isinstance(broker, OrderCanceller):
        for child in _children(state, client_id):
            if child["status"] == "sent" and (child["child_state"] or "") not in TERMINAL:
                try:
                    broker.cancel_order(child["child_client_id"])
                except Exception as exc:
                    _log.warning(
                        "algo_slices.cancel_failed", client_id=child["child_client_id"],
                        error=str(exc),
                    )  # fmt: skip
        _reconcile_children(
            state, cast(Broker, broker), _portfolio_of(state, client_id), [client_id], clock.now()
        )
    return settle_parent(state, client_id, clock.now(), cancelled=True)


def _portfolio_of(state: SqliteState, client_id: str) -> str:
    return state.sql("SELECT portfolio_id FROM algo_parents WHERE client_id = ?", [client_id])[0][
        "portfolio_id"
    ]


__all__ = [
    "HALT_STOP_REASON",
    "NOT_TRADING_REASON",
    "STRATEGY_STOP_REASON",
    "ParentView",
    "SliceRun",
    "cancel_parent",
    "child_order",
    "get_parent",
    "is_parent",
    "list_parents",
    "open_parent_count",
    "parent_state_of",
    "parents_recorded",
    "send_child",
    "settle_parent",
    "start_parent",
    "stop_parents",
    "stop_strategy_parents",
    "work_parents",
]
