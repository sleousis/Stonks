"""When an intraday portfolio may trade real money (REQ-LEAD-INTRA-4).

Four checks over its own paper sessions on real-time prices:

- 20 finished sessions (traded from the first half hour to the close),
- 30 filled orders in them,
- no unexplained drift over the last 20: no broker report with an
  unexplained item, and no day whose replay decided something else
  (:mod:`stonks.engine.parity`). A bad day leaves the window after 20 more
  sessions,
- a mean fill cost within 1.5 times what the backtest's cost model expects
  for the same orders.

The checks are part of the portfolio's promotion report, and the engine
refuses a real-money book until they pass (:func:`real_money_problem`), so
a portfolio that was promoted for daily trading cannot skip them.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import date
from typing import Any

from stonks.production.live.gates import DriftSource, GateCheck, ReconcileReportDrift
from stonks.store.state import SqliteState

SESSIONS = 20
FILLED_ORDERS = 30
COST_RATIO = 1.5
_BPS = 10_000.0


def intraday_checks(
    state: SqliteState, portfolio_id: str, *, drift: DriftSource | None = None
) -> list[GateCheck]:
    """The checklist, always all four."""
    rows = state.sql(
        "SELECT * FROM intraday_sessions WHERE portfolio_id = ? AND paper = 1 AND finished = 1"
        " ORDER BY day DESC",
        [portfolio_id],
    )
    done, filled = len(rows), sum(int(r["filled_orders"]) for r in rows)
    days = [date.fromisoformat(r["day"]) for r in rows]
    return [
        GateCheck(
            "intraday_sessions",
            done >= SESSIONS,
            f"{done} of {SESSIONS} finished paper sessions on real-time prices",
            value=done,
            required=SESSIONS,
        ),
        GateCheck(
            "intraday_orders",
            filled >= FILLED_ORDERS,
            f"{filled} of {FILLED_ORDERS} filled orders in them",
            value=filled,
            required=FILLED_ORDERS,
        ),
        _drift(state, portfolio_id, rows[:SESSIONS], drift or ReconcileReportDrift()),
        _cost(state, portfolio_id, days),
    ]


def _drift(
    state: SqliteState, portfolio_id: str, rows: list[Any], source: DriftSource
) -> GateCheck:
    name = "intraday_no_drift"
    if not rows:
        return GateCheck(name, False, "no finished paper session yet")
    bad = [
        str(r["day"])
        for r in rows
        if r["check_status"] == "differs"
        or (source.unexplained(state, portfolio_id, date.fromisoformat(r["day"])) or 0) > 0
    ]
    if bad:
        return GateCheck(
            name,
            False,
            f"{len(bad)} of the last {len(rows)} sessions have an unexplained difference,"
            f" the latest on {bad[0]}",
            value=len(bad),
            required=0,
        )
    unchecked = sum(1 for r in rows if r["check_status"] != "same")
    if unchecked == len(rows):
        return GateCheck(name, False, "no session was replayed after the close yet")
    return GateCheck(
        name, True, f"no unexplained difference in {len(rows) - unchecked} replayed sessions", 0, 0
    )


def fill_costs(
    state: SqliteState, portfolio_id: str, days: Iterable[date]
) -> tuple[float, float, int] | None:
    """The mean cost of the filled orders of ``days`` in bps, what the
    backtest's cost model expected, and how many orders count. ``None``
    without an order that has both."""
    wanted = {d.isoformat() for d in days}
    rows = state.sql(
        "SELECT o.client_id, o.side, o.decision_price, o.expected_cost_bps,"
        " substr(o.decided_at, 1, 10) AS day, f.quantity, f.price, f.fee, f.arrival_price"
        " FROM orders o JOIN fills f ON f.order_client_id = o.client_id"
        " WHERE o.portfolio_id = ? AND o.expected_cost_bps IS NOT NULL"
        " AND o.decision_price > 0 AND f.quantity > 0",
        [portfolio_id],
    )
    paid = expected = notional = 0.0
    orders: set[str] = set()
    for r in rows:
        if r["day"] not in wanted:
            continue
        # from the price the order met, as the cost model counts
        arrival = float(r["arrival_price"] or r["decision_price"])
        size = float(r["quantity"]) * arrival
        sign = 1.0 if r["side"] == "buy" else -1.0
        paid += sign * (float(r["price"]) - arrival) * float(r["quantity"]) + float(r["fee"] or 0)
        expected += float(r["expected_cost_bps"]) / _BPS * size
        notional += size
        orders.add(str(r["client_id"]))
    if not orders or notional <= 0:
        return None
    return paid / notional * _BPS, expected / notional * _BPS, len(orders)


def _cost(state: SqliteState, portfolio_id: str, days: list[date]) -> GateCheck:
    name = "intraday_fill_cost"
    found = fill_costs(state, portfolio_id, days)
    if found is None:
        return GateCheck(name, False, "no filled order to compare with the backtest's cost yet")
    paid, expected, orders = found
    limit = COST_RATIO * expected
    return GateCheck(
        name,
        paid <= limit,
        f"fills cost {paid:.1f} bps on average over {orders} orders, the backtest expects"
        f" {expected:.1f} (at most {limit:.1f})",
        value=round(paid, 2),
        required=round(limit, 2),
    )


def real_money_problem(state: SqliteState, books: Iterable[Any]) -> str | None:
    """Why a broker book at a real-money stage may not trade during the day
    yet, or ``None``. ``books`` carry ``portfolio_id`` and ``broker``."""
    from stonks.production.live.stages import REAL_MONEY, get_stage

    for book in books:
        if book.broker == "simulated" or get_stage(state, book.portfolio_id) not in REAL_MONEY:
            continue
        failed = [c for c in intraday_checks(state, book.portfolio_id) if not c.passed]
        if failed:
            return (
                f"engine book {book.id} cannot trade real money yet: {failed[0].detail}."
                f" {len(failed)} of 4 checks are open"
            )
    return None
