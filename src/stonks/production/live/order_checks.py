"""Each order type goes through the exchange's check-only mode before real
money there (REQ-LEAD-COIN-18, owner decision LEAD24).

The exchange reads the order, checks the key, the size and the price, and
places nothing. One smallest buy per order type is enough, and each answer
is a row of ``exchange_order_checks`` that never changes. The gate out of
the practice stage asks for a passed check of every type, made in this stay
at the stage and not older than ``order_check_max_age_days``. An exchange
without such a mode has nothing to check: its first real orders are the
first proof, at the smallest size.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.types import Order
from stonks.execution.brokers.base import BrokerUnavailableError
from stonks.execution.brokers.practice import PracticeVenue, smallest_order
from stonks.store.state import SqliteState

__all__ = ["OrderCheck", "latest_order_checks", "practised_ticker", "run_order_checks"]

#: How far under the ask the limit order of a check sits.
_UNDER = 0.95


@dataclass(frozen=True)
class OrderCheck:
    order_type: str
    ticker: str
    quantity: float
    passed: bool
    detail: str
    checked_at: datetime
    checked_by: str


def practised_ticker(state: SqliteState, portfolio_id: str) -> str | None:
    """The coin the portfolio last traded in practice."""
    rows = state.sql(
        "SELECT ticker FROM practice_orders WHERE portfolio_id = ?"
        " ORDER BY placed_at DESC, client_id LIMIT 1",
        [portfolio_id],
    )
    return str(rows[0]["ticker"]) if rows else None


def run_order_checks(
    state: SqliteState,
    portfolio_id: str,
    venue: PracticeVenue,
    ticker: str,
    order_types: Sequence[str],
    *,
    by: str,
    clock: Clock = SYSTEM_CLOCK,
) -> list[OrderCheck]:
    """Ask the exchange to check one smallest buy of ``ticker`` per order
    type, and keep each answer. No answer at all is not kept: it raises,
    and the check can be run again."""
    terms = venue.market_terms(ticker)
    quote = venue.quotes([ticker]).get(ticker)
    price = quote.ask if quote is not None else None
    if not price:
        raise BrokerUnavailableError(f"no live price for {ticker}: nothing was checked")
    out: list[OrderCheck] = []
    for kind in order_types:
        limit = price * _UNDER if kind == "limit" else None
        order = Order(
            client_id=f"check-{uuid.uuid4().hex}",
            ticker=ticker,
            side="buy",
            quantity=smallest_order(terms, limit or price),
            order_type=kind,  # type: ignore[arg-type]
            limit_price=limit,
        )
        passed, detail = True, "the exchange would take it"
        try:
            venue.check_order(order)
        except BrokerUnavailableError:
            raise
        except Exception as exc:
            passed, detail = False, str(exc)
        now = clock.now().astimezone(UTC)
        state.execute(
            "INSERT INTO exchange_order_checks (portfolio_id, order_type, ticker, quantity,"
            " passed, detail, checked_at, checked_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [portfolio_id, kind, ticker, order.quantity, int(passed), detail, now.isoformat(), by],
        )
        out.append(OrderCheck(kind, ticker, order.quantity, passed, detail, now, by))
    return out


def latest_order_checks(
    state: SqliteState, portfolio_id: str, *, since: date | None = None
) -> dict[str, OrderCheck]:
    """The newest check of each order type, passed or not, from ``since``
    on: a refusal after a pass takes its place."""
    rows = state.sql(
        "SELECT * FROM exchange_order_checks WHERE portfolio_id = ?"
        " AND substr(checked_at, 1, 10) >= ? ORDER BY id",
        [portfolio_id, since.isoformat() if since else "0000"],
    )
    return {
        str(r["order_type"]): OrderCheck(
            order_type=str(r["order_type"]),
            ticker=str(r["ticker"]),
            quantity=float(r["quantity"]),
            passed=bool(r["passed"]),
            detail=str(r["detail"]),
            checked_at=datetime.fromisoformat(str(r["checked_at"])),
            checked_by=str(r["checked_by"]),
        )
        for r in rows
    }
