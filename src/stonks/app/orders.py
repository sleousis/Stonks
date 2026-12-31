"""OrdersService — orders and fills recorded by production ticks."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from typing import Any, Literal

from stonks.app.book_stamp import BookStamped
from stonks.app.context import AppContext
from stonks.app.order_sync import OrderSyncView, order_sync_view
from stonks.app.pagination import CursorPage, Keyset, and_where
from stonks.app.price_currency import Priced, price_views
from stonks.app.serialize import UtcText
from stonks.app.strategy_names import StrategyNamed, name_views
from stonks.core.clock import SYSTEM_CLOCK
from stonks.production.asked_price import asked_price
from stonks.production.ledger import ledger_filter
from stonks.production.live.stamp import BookStamps


class OrderView(Priced, StrategyNamed, BookStamped):
    client_id: str
    #: The book the order belongs to (null on rows from before portfolios).
    portfolio_id: str | None = None
    tick_id: str | None
    strategy_id: str | None
    ticker: str
    side: str
    quantity: float
    order_type: str
    limit_price: float | None
    #: What the person or the strategy asked for. ``order_type`` and
    #: ``limit_price`` are the order as it was sent: the price band sends a
    #: market order as a limit at the worst price it may trade at.
    asked_order_type: str = "market"
    asked_limit_price: float | None = None
    #: That worst price, when the price band set or tightened it. Null when
    #: the order went out as asked.
    price_limit: float | None = None
    status: str
    #: The fine order state (``pending``, ``submitted``, ``accepted``,
    #: ``partially_filled``, ``filled``, ``pending_cancel``, ``cancelled``,
    #: ``expired``, ``rejected`` or ``unknown``). ``None`` on older rows,
    #: which only have ``status``.
    state: str | None = None
    #: Why the order ended in its status (e.g. the broker's rejection
    #: message); None when there is nothing to explain.
    status_reason: str | None = None
    broker_order_id: str | None
    created_at: UtcText
    updated_at: UtcText
    #: Who decided the order: ``strategy`` (the tick) or ``manual`` (a person).
    origin: Literal["strategy", "manual"] = "strategy"
    #: Why a person placed a manual order.
    manual_reason: str | None = None
    #: Who placed a manual order (``user:<id>``).
    placed_by: str | None = None
    #: The order a changed manual order replaced.
    replaces_client_id: str | None = None
    #: The trigger price of a stop order (a protective stop, roadmap 19.10).
    stop_price: float | None = None
    #: How long the order works at the broker: ``day``, ``gtc`` (until
    #: cancelled), ``opg`` (the opening auction) or ``ioc``. ``None``: the
    #: broker's default.
    time_in_force: str | None = None
    #: A protective stop Stonks placed after an entry filled. It works until
    #: the position closes, follows the position's size, and its fill is a
    #: stop-out of the strategy that held the position.
    protective: bool = False
    #: What has filled so far, summed over the order's fills (REQ-EXEC-ORD-10).
    filled_quantity: float = 0.0
    #: The part not filled: still working while the order is open, cancelled
    #: once it ended. Never counted as filled.
    remaining_quantity: float = 0.0
    #: The quantity-weighted average price of the fills, null with no fill.
    avg_fill_price: float | None = None


class FillView(Priced, BookStamped):
    id: int
    order_client_id: str
    tick_id: str | None
    ticker: str
    #: The order's side (``buy`` or ``sell``); null when the order is gone.
    side: str | None = None
    quantity: float
    price: float
    fee: float
    #: The currency the fee was charged in; null is the book's own.
    fee_currency: str | None = None
    #: Units of the portfolio currency per one unit of ``fee_currency`` on
    #: the day of the fill. Null while no rate is stored (REQ-EXEC-ORD-7).
    fee_fx_rate: float | None = None
    filled_at: UtcText


#: Newest first, ending in a unique key (REQ-API-LIST-9).
_ORDER_KEYS = Keyset("created_at", "rowid")
_FILL_KEYS = Keyset("f.filled_at", "f.id")


class OrdersService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] | None = None) -> None:
        self._ctx = context
        self._clock = clock or (lambda: SYSTEM_CLOCK.now())

    def broker_sync(self, portfolio_id: str) -> OrderSyncView:
        """When Stonks last read the book's broker, and the orders whose
        state there is not known (REQ-EXEC-ORD-13)."""
        with self._ctx.state() as state:
            return order_sync_view(state, self._ctx.settings, portfolio_id, self._clock())

    def orders(
        self,
        *,
        tick_id: str | None = None,
        strategy_id: str | None = None,
        ticker: str | None = None,
        status: str | None = None,
        origin: str | None = None,
        limit: int,
        offset: int,
        portfolio_id: str,
        cursor: str | None = None,
    ) -> CursorPage[OrderView]:
        """One portfolio's orders, newest first. The caller names the
        portfolio (the route resolves one the caller owns), never a default
        (BE-46). ``cursor`` continues after a page's ``next_cursor``."""
        statuses = [s.strip() for s in (status or "").split(",") if s.strip()]
        clause, params = _where(
            {
                "tick_id": tick_id,
                "strategy_id": strategy_id,
                "ticker": ticker,
                "status": statuses[0] if len(statuses) == 1 else None,
                "origin": origin,
            }
        )
        if len(statuses) > 1:
            # Several statuses, comma separated: any of them ("pending,submitted").
            marks = ", ".join("?" for _ in statuses)
            clause = f"{clause}{' AND ' if clause else ' WHERE '}status IN ({marks})"
            params = [*params, *statuses]
        with self._ctx.state() as state:
            clause, params = _scoped(state, "orders", portfolio_id, None, clause, params)
            total = int(state.sql(f"SELECT COUNT(*) FROM orders{clause}", params)[0][0])
            after, after_params = _ORDER_KEYS.after(cursor)
            rows = state.sql(
                f"SELECT *, rowid AS row_key FROM orders{and_where(clause, after)}"
                f" ORDER BY {_ORDER_KEYS.order_by} LIMIT ? OFFSET ?",
                [*params, *after_params, limit + 1, offset],
            )
            next_cursor = _ORDER_KEYS.next_cursor(rows, ("created_at", "row_key"), limit)
            rows = [{k: v for k, v in dict(r).items() if k != "row_key"} for r in rows[:limit]]
            filled = _filled(state, [r["client_id"] for r in rows])
            stamps = BookStamps(state, self._ctx.settings)
            views = [
                OrderView(
                    **dict(r),
                    **_fill_fields(float(r["quantity"]), filled.get(r["client_id"])),
                    **stamps.get(portfolio_id, r["strategy_id"]).fields(),
                    **asked_price(
                        r["order_type"],
                        r["limit_price"],
                        ticker=r["ticker"],
                        tick_id=r["tick_id"],
                        context=r.get("decision_context_json"),
                    ).fields(),
                )
                for r in rows
            ]
            items = list(name_views(state, views))
        price_views(self._ctx, items, portfolio_id=portfolio_id)
        return CursorPage[OrderView](
            items=items, total=total, limit=limit, offset=offset, next_cursor=next_cursor
        )

    def fills(
        self,
        *,
        tick_id: str | None = None,
        ticker: str | None = None,
        order_client_id: str | None = None,
        limit: int,
        offset: int,
        portfolio_id: str,
        cursor: str | None = None,
    ) -> CursorPage[FillView]:
        """One portfolio's fills, newest first. The caller names the
        portfolio (BE-46). ``cursor`` continues after a page's
        ``next_cursor``."""
        clause, params = _where(
            {"o.tick_id": tick_id, "f.ticker": ticker, "f.order_client_id": order_client_id}
        )
        with self._ctx.state() as state:
            clause, params = _scoped(state, "fills", portfolio_id, "f", clause, params)
            base = "FROM fills f LEFT JOIN orders o ON o.client_id = f.order_client_id"
            total = int(state.sql(f"SELECT COUNT(*) {base}{clause}", params)[0][0])
            after, after_params = _FILL_KEYS.after(cursor)
            rows = state.sql(
                f"SELECT f.*, o.tick_id AS tick_id, o.side AS side,"
                f" o.strategy_id AS strategy_id {base}{and_where(clause, after)}"
                f" ORDER BY {_FILL_KEYS.order_by} LIMIT ? OFFSET ?",
                [*params, *after_params, limit + 1, offset],
            )
            next_cursor = _FILL_KEYS.next_cursor(rows, ("filled_at", "id"), limit)
            rows = rows[:limit]
            stamps = BookStamps(state, self._ctx.settings)
            items = [
                FillView(**dict(r), **stamps.get(portfolio_id, r["strategy_id"]).fields())
                for r in rows
            ]
        price_views(self._ctx, items, portfolio_id=portfolio_id)
        return CursorPage[FillView](
            items=items, total=total, limit=limit, offset=offset, next_cursor=next_cursor
        )


def _filled(state: Any, client_ids: list[str]) -> dict[str, tuple[float, float]]:
    """Filled quantity and notional per order, for one page of orders."""
    if not client_ids:
        return {}
    marks = ", ".join("?" for _ in client_ids)
    rows = state.sql(
        "SELECT order_client_id AS cid, SUM(quantity + fee_units) AS qty,"
        " SUM((quantity + fee_units) * price) AS notional"
        f" FROM fills WHERE order_client_id IN ({marks}) GROUP BY order_client_id",
        client_ids,
    )
    return {r["cid"]: (float(r["qty"] or 0.0), float(r["notional"] or 0.0)) for r in rows}


def _fill_fields(quantity: float, filled: tuple[float, float] | None) -> dict[str, Any]:
    """Filled, remaining and the average fill price of one order."""
    qty, notional = filled or (0.0, 0.0)
    return {
        "filled_quantity": qty,
        "remaining_quantity": max(quantity - qty, 0.0),
        "avg_fill_price": notional / qty if qty > 0 else None,
    }


def _scoped(
    state: Any, table: Any, portfolio_id: str, alias: str | None, clause: str, params: list[Any]
) -> tuple[str, list[Any]]:
    """``clause`` narrowed to one portfolio's rows."""
    where, extra = ledger_filter(state, table, portfolio_id, alias=alias)
    joiner = " AND " if clause else " WHERE "
    return f"{clause}{joiner}{where}", [*params, *extra]


def _where(filters: dict[str, Any]) -> tuple[str, list[Any]]:
    """``WHERE`` clause over fixed (code-defined) column names."""
    parts = [f"{col} = ?" for col, v in filters.items() if v is not None]
    params = [v for v in filters.values() if v is not None]
    return (f" WHERE {' AND '.join(parts)}" if parts else ""), params
