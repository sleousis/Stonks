"""Waiting order tickets and splits (REQ-LEAD-PLAN-12, P13).

A ticket is written after the close and sent before a later open. When a
split takes effect in between, its shares and prices are still the old
ones: 10 shares at 400 are now 40 shares at 100. :func:`rescale_waiting_tickets`
works the ticket out again in new shares before it is sent (quantity times
the ratio, prices divided by it), for a ticket that waits for a person and
for one already approved. The money of the order stays the same, so an
approval given before still covers it. A reverse split that leaves less
than one share closes the ticket as expired, with the reason.

Each split is applied to a ticket once: the ticket's reason lists the
splits it already counted. A ticket that was sent is an order, which
:mod:`stonks.production.corporate_actions` scales.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import date
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK, iso_now
from stonks.core.corporate_actions import Split
from stonks.core.types import Order
from stonks.logging import get_logger
from stonks.plans.splits import split_shares
from stonks.production.tickets import (
    OPEN_STATUSES,
    order_from_json,
    order_to_json,
    set_ticket_status,
)
from stonks.store.state import SqliteState

__all__ = ["SplitReader", "lake_split_reader", "rescale_waiting_tickets"]

_log = get_logger("stonks.production.ticket_splits")

#: The splits of the tickers, any date.
SplitReader = Callable[[Sequence[str]], Sequence[Split]]


def lake_split_reader(open_lake: Callable[[], Any]) -> SplitReader:
    """Reads the lake's splits, opening it only when a ticket waits."""

    def read(tickers: Sequence[str]) -> Sequence[Split]:
        from stonks.store.corporate_actions import LakeCorporateActions

        with open_lake() as lake:
            events = LakeCorporateActions(lake).load(list(tickers))
        return [e for t in tickers for e in events.for_ticker(t) if isinstance(e, Split)]

    return read


def rescale_waiting_tickets(
    state: SqliteState, splits: SplitReader, today: date, *, portfolio_id: str | None = None
) -> list[str]:
    """Work out every waiting ticket again whose ticker split after it was
    decided and on or before ``today``. Returns the ids changed. Splits that
    cannot be read leave the tickets as they are (logged): the submit's
    price check then stops a price that is off by the ratio."""
    waiting = sorted(OPEN_STATUSES)
    marks = ",".join("?" for _ in waiting)
    sql = f"SELECT * FROM order_tickets WHERE status IN ({marks})"
    params: list[Any] = [*waiting]
    if portfolio_id is not None:
        sql += " AND portfolio_id = ?"
        params.append(portfolio_id)
    rows = state.sql(sql + " ORDER BY id", params)
    if not rows:
        return []
    try:
        found = splits(sorted({r["ticker"] for r in rows}))
    except Exception as exc:
        _log.warning("ticket_splits.unreadable", error=type(exc).__name__)
        return []
    changed: list[str] = []
    for row in rows:
        reason = json.loads(row["reason_json"] or "{}")
        counted = {s["ex_date"] for s in reason.get("splits", [])}
        decided = date.fromisoformat(row["as_of"])
        due = sorted(
            (
                s
                for s in found
                if s.ticker == row["ticker"]
                and decided < s.ex_date <= today
                and s.ex_date.isoformat() not in counted
            ),
            key=lambda s: s.ex_date,
        )
        if due and _rescale(state, dict(row), reason, due):
            changed.append(row["id"])
    return changed


def _rescale(
    state: SqliteState, row: dict[str, Any], reason: dict[str, Any], due: Sequence[Split]
) -> bool:
    ratio = 1.0
    for split in due:
        ratio *= split.ratio
    old = order_from_json(row["order_json"])
    if split_shares(old.quantity, ratio) <= 0:
        set_ticket_status(
            state,
            row["id"],
            "expired",
            now=SYSTEM_CLOCK.now(),
            reason=f"{row['ticker']} split, and the order is now less than one share",
        )
        return True
    order = _scaled(old, ratio)
    preview = json.loads(row["preview_json"] or "{}")
    if isinstance(preview.get("reference_price"), int | float):
        preview["reference_price"] = preview["reference_price"] / ratio
    reason["splits"] = [
        *reason.get("splits", []),
        *(
            {
                "ex_date": s.ex_date.isoformat(),
                "ratio": s.ratio,
                "quantity_before": float(row["quantity"]),
            }
            for s in due
        ),
    ]
    with state.transaction():
        cur = state.execute(
            "UPDATE order_tickets SET quantity = ?, limit_price = ?, order_json = ?,"
            " preview_json = ?, reason_json = ?, updated_at = ?"
            " WHERE id = ? AND status = ? AND quantity = ?",
            [
                order.quantity,
                order.limit_price,
                order_to_json(order),
                json.dumps(preview, sort_keys=True, default=str),
                json.dumps(reason, sort_keys=True, default=str),
                iso_now(SYSTEM_CLOCK),
                row["id"],
                row["status"],
                row["quantity"],
            ],
        )
    return bool(cur.rowcount)


def _scaled(order: Order, ratio: float) -> Order:
    """The order in new shares. Whole shares stay whole, rounded down."""

    def price(value: float | None) -> float | None:
        return value / ratio if value is not None else None

    return replace(
        order,
        quantity=split_shares(order.quantity, ratio),
        limit_price=price(order.limit_price),
        decision_price=price(order.decision_price),
        stop_price=price(order.stop_price),
    )
