"""How fresh a book's orders are: the last time Stonks heard from the
broker, and the orders whose state there is not known (REQ-EXEC-ORD-13).

The last sync is the newest of the connection's own sync and the newest
broker check that reached the broker. A check that met an outage or failed
does not count. A simulated book has no broker, so it is never stale, and
neither is a book that only reads imported statements.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from pydantic import BaseModel, Field

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.serialize import UtcDatetime, UtcText
from stonks.config import Settings
from stonks.execution.order_state import unknown_orders
from stonks.store.state import SqliteState

#: A book at a broker not heard from for this long is stale (REQ-EXEC-ORD-13).
STALE_AFTER = timedelta(minutes=15)

#: Broker checks that read the broker (``outage`` and ``fault`` did not).
_REACHED = ("clean", "warn", "drift")


class UnknownOrderView(BaseModel):
    client_id: str
    ticker: str
    side: str
    quantity: float
    created_at: UtcText


class OrderSyncView(BaseModel):
    """Whether the orders shown are what the broker has now."""

    portfolio_id: str
    at_broker: bool = Field(description="The orders of this book go to a broker.")
    last_sync_at: UtcDatetime | None = Field(
        default=None, description="When Stonks last read the broker. null: not yet."
    )
    stale: bool = Field(description="At a broker, and not read for over 15 minutes.")
    unknown: list[UnknownOrderView] = Field(
        default_factory=list[UnknownOrderView],
        description="Orders the broker has not confirmed or refused. No new order goes out in "
        "this book until they are settled.",
    )


def order_sync_view(
    state: SqliteState, settings: Settings, portfolio_id: str, now: datetime
) -> OrderSyncView:
    at_broker = _at_broker(state, settings, portfolio_id)
    last = _last_sync(state, portfolio_id) if at_broker else None
    return OrderSyncView(
        portfolio_id=portfolio_id,
        at_broker=at_broker,
        last_sync_at=last,
        stale=at_broker and (last is None or now - last > STALE_AFTER),
        unknown=_unknown(state, portfolio_id),
    )


def _at_broker(state: SqliteState, settings: Settings, portfolio_id: str) -> bool:
    if portfolio_id == DEFAULT_PORTFOLIO_ID and settings.brokers.kind != "simulated":
        return True
    from stonks.app.manual_orders import imported_only

    rows = state.sql("SELECT kind FROM portfolios WHERE id = ?", [portfolio_id])
    return bool(rows) and rows[0]["kind"] == "broker" and not imported_only(state, portfolio_id)


def _last_sync(state: SqliteState, portfolio_id: str) -> datetime | None:
    marks = ", ".join("?" for _ in _REACHED)
    rows = state.sql(
        "SELECT c.last_sync_at AS at FROM portfolios p"
        " JOIN broker_connections c ON c.id = p.broker_connection_id WHERE p.id = ?"
        " UNION ALL"
        f" SELECT MAX(taken_at) FROM reconcile_reports WHERE portfolio_id = ? AND status IN ({marks})",
        [portfolio_id, portfolio_id, *_REACHED],
    )
    times = [_utc(str(r["at"])) for r in rows if r["at"]]
    return max(times) if times else None


def _utc(text: str) -> datetime:
    at = datetime.fromisoformat(text)
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _unknown(state: SqliteState, portfolio_id: str) -> list[UnknownOrderView]:
    ids = unknown_orders(state, portfolio_id)
    if not ids:
        return []
    marks = ", ".join("?" for _ in ids)
    rows = state.sql(
        "SELECT client_id, ticker, side, quantity, created_at FROM orders"
        f" WHERE client_id IN ({marks}) ORDER BY created_at, client_id",
        list(ids),
    )
    return [UnknownOrderView(**dict(r)) for r in rows]
