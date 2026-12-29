"""The first real orders at an exchange with no test account stay at its
smallest size (REQ-LEAD-COIN-18, owner decision LEAD24).

Practice cannot show that a real order, its cancel and its fill work, so
the first ten do it with as little money as the exchange takes. An order
counts once it filled, at least in part.

Two places hold them. The ``first_real_orders`` risk rule cuts the book's
opening orders to that size, so they still go out. The guard on the broker
(:func:`hold_first_orders`) refuses anything larger from any other path: a
manual order, a ticket, an algo slice. Orders that close a position are
never held (P28).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any, Protocol, runtime_checkable

from stonks.core.types import Order
from stonks.execution.brokers.base import OrderRejectedError
from stonks.execution.brokers.practice import PracticeVenue, smallest_order
from stonks.logging import get_logger
from stonks.production.live.practice import own_fills
from stonks.production.live.stage_guard import order_closes
from stonks.production.live.stages import stage_history, trades_real_money
from stonks.store.state import SqliteState

__all__ = [
    "FIRST_ORDERS",
    "FirstOrdersHeld",
    "first_order_sizes",
    "first_orders_left",
    "hold_first_orders",
]

_log = get_logger("stonks.production.live.first_orders")

#: How many real orders are held to the smallest size.
FIRST_ORDERS = 10
#: The room the guard gives an order over the smallest size at its own
#: quote, for a price that moved after the order was sized. It only matters
#: where the smallest value, not the smallest amount, decides.
_MOVED = 0.25


@runtime_checkable
class FirstOrdersHeld(Protocol):
    """A broker whose first real orders are held."""

    def first_order_sizes(self, tickers: Sequence[str]) -> Mapping[str, float] | None:
        """The size of each ticker's next opening order, ``None`` once the
        first orders are behind the portfolio. A ticker left out has no
        size the exchange could tell."""
        ...


def first_orders_left(state: SqliteState, portfolio_id: str) -> int:
    """How many of the first real orders have not filled yet."""
    ever = [
        c.created_at
        for c in stage_history(state, portfolio_id, 10_000)
        if trades_real_money(c.to_stage)
    ]
    if not ever:
        return FIRST_ORDERS
    real = own_fills(state, portfolio_id, order_id="o.client_id", stage="live_small")
    rows = state.sql(
        "SELECT COUNT(*) AS n FROM orders o WHERE o.portfolio_id = ?"
        " AND o.status IN ('filled', 'partially_filled')"
        f" AND julianday(o.created_at) >= julianday(?){real}",
        [portfolio_id, ever[-1]],
    )
    return max(FIRST_ORDERS - int(rows[0]["n"]), 0)


def hold_first_orders[B](broker: B, left: Callable[[], int]) -> B:
    """Hold ``broker``'s opening orders to the smallest size while ``left``
    says some of the first ones are still to come. Set on this very object,
    so every capability check still sees the adapter. A count or a size
    that cannot be read opens nothing."""
    venue: PracticeVenue = broker  # type: ignore[assignment]
    send: Callable[..., Any] = broker.place_order  # type: ignore[attr-defined]

    def sizes(tickers: Sequence[str]) -> Mapping[str, float] | None:
        if left() <= 0:
            return None
        out: dict[str, float] = {}
        quotes = venue.quotes(tickers)
        for ticker in tickers:
            quote = quotes.get(ticker)
            price = (quote.ask or quote.reference) if quote is not None else None
            if not price:
                continue
            try:
                out[ticker] = smallest_order(venue.market_terms(ticker), price)
            except Exception as exc:
                _log.warning("first_orders.size_unknown", ticker=ticker, error=str(exc))
        return out

    def place_order(order: Order, *args: Any, **kwargs: Any) -> Any:
        if not order_closes(order):
            # a stopped key or exchange is the better answer, so it comes first
            venue.check_rules(order)
            _check(order)
        return send(order, *args, **kwargs)

    def _check(order: Order) -> None:
        try:
            remaining = left()
            if remaining <= 0:
                return
            quote = venue.quotes([order.ticker]).get(order.ticker)
            price = (quote.ask or quote.reference) if quote is not None else None
            if not price:
                raise ValueError("no live price")
            most = smallest_order(venue.market_terms(order.ticker), price, headroom=_MOVED)
        except Exception as exc:
            raise OrderRejectedError(
                f"the first {FIRST_ORDERS} real orders stay at the exchange's smallest size, and"
                f" that size could not be read ({exc})"
            ) from exc
        if order.quantity > most * (1 + 1e-9):
            raise OrderRejectedError(
                f"the first {FIRST_ORDERS} real orders stay at the exchange's smallest size:"
                f" at most {most:g} {order.ticker} now, {remaining} still to go"
            )

    setattr(broker, "first_order_sizes", sizes)  # noqa: B010 - an instance attribute
    setattr(broker, "place_order", place_order)  # noqa: B010 - an instance attribute
    return broker


def first_order_sizes(broker: object, tickers: Sequence[str]) -> Mapping[str, float] | None:
    """The sizes ``broker`` holds its next opening orders to, ``None`` when
    it holds none. An answer that cannot be read holds every ticker at
    nothing, so the book opens nothing."""
    if not isinstance(broker, FirstOrdersHeld):
        return None
    try:
        return broker.first_order_sizes(tickers)
    except Exception as exc:
        _log.warning("first_orders.unreadable", error=str(exc))
        return {}
