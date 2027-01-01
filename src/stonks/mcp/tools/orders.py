"""Manual order tools (roadmap 20.1): place, change and cancel your own
orders. Each needs ``confirm=true``. Without it, ``place_order`` and
``change_order`` return the API's preview (every check, nothing placed) and
``cancel_order`` returns the order. A book that trades real money needs a
fresh second factor, which a token never has: those orders are placed in
the web app."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    READ,
    WRITE,
    Confirm,
    Limit,
    Offset,
    PortfolioId,
    Ticker,
    ToolContext,
    drop_none,
    items,
    seg,
)

#: Places or cancels an order: destructive, and a new client id each time.
ORDER = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)

OrderReason = Annotated[
    str, Field(min_length=3, max_length=500, description="why you trade (recorded and audited)")
]
ClientKey = Annotated[
    str | None,
    Field(
        pattern=r"^[A-Za-z0-9_.\-]{1,64}$",
        description="your idempotency key: the same key places the order once",
    ),
]
DRAFT_HINTS = {409: "The draft was refused by a check (price band, caps or an unknown ticker)"}
#: A resting stop waits at the broker for its trigger price.
OrderType = Annotated[
    Literal["market", "limit", "stop", "stop_limit"],
    Field(
        description="market, limit (with limit_price), stop (with trigger_price) or stop_limit "
        "(with both). A stop rests at the broker until the price reaches its trigger"
    ),
]
ConfirmAmount = Annotated[
    float | None,
    Field(
        gt=0,
        description="a large order's amount typed back by the person, in the portfolio's "
        "currency. Needed when the preview's large_order is set: ask them, never fill it in",
    ),
]
ORDER_HINTS = {
    409: "The order was refused by a check (Stop trading, a halt or a risk rule)",
}


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=ORDER)
    async def place_order(
        ticker: Ticker,
        side: Annotated[Literal["buy", "sell"], Field(description="buy or sell")],
        quantity: Annotated[float, Field(gt=0, description="how many shares or units")],
        reason: OrderReason,
        portfolio_id: PortfolioId = None,
        order_type: OrderType = "market",
        limit_price: Annotated[
            float | None,
            Field(
                gt=0,
                description="required for a limit order, in the instrument's money currency (pounds, not pence)",
            ),
        ] = None,
        client_id: ClientKey = None,
        allow_reduce: Annotated[
            bool, Field(description="accept a smaller order when a risk rule shrinks it")
        ] = False,
        trigger_price: Annotated[
            float | None,
            Field(
                gt=0,
                description="the price that triggers a stop or stop_limit order: above the latest close for a buy, below it for a sell",
            ),
        ] = None,
        time_in_force: Annotated[
            Literal["day", "gtc"] | None,
            Field(
                description="day (the session) or gtc (until cancelled, stops only); default the broker's own"
            ),
        ] = None,
        stop_price: Annotated[
            float | None,
            Field(
                gt=0,
                description="a protective stop for this entry: below a buy, above a short sale",
            ),
        ] = None,
        target_price: Annotated[
            float | None,
            Field(gt=0, description="where the person plans to take the profit (recorded)"),
        ] = None,
        confirm_amount: ConfirmAmount = None,
        override_id: Annotated[
            str | None,
            Field(
                pattern=r"^[A-Za-z0-9_.:\-]{1,120}$",
                description="a one-time override the person made in the web app for one blocked rule of this order",
            ),
        ] = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Place a manual order on one of your portfolios. It goes through
        Stop trading, every halt and every risk rule, like a strategy's order.
        Without confirm=true returns the preview (what would be placed, the
        risk rules' adjustments) and places nothing. A large order
        also needs its amount from the person (confirm_amount). Real-money books are
        refused here: place those in the web app with a fresh second factor."""
        body = drop_none(
            {
                "portfolio_id": portfolio_id,
                "ticker": ticker,
                "side": side,
                "quantity": quantity,
                "order_type": order_type,
                "limit_price": limit_price,
                "reason": reason,
                "client_id": client_id,
                "allow_reduce": allow_reduce,
                "trigger_price": trigger_price,
                "time_in_force": time_in_force,
                "stop_price": stop_price,
                "target_price": target_price,
                "confirm_amount": confirm_amount,
                "override_id": override_id,
            }
        )
        if not confirm:
            checked = await t.post("/api/orders/manual/preview", body, hints=ORDER_HINTS)
            warnings = []
            if checked.get("live"):
                warnings.append(
                    "this book trades real money: the order must be placed in the web app "
                    "with a fresh second factor"
                )
            if checked.get("large_order"):
                warnings.append(
                    "this is a large order: ask the person for its amount in the portfolio's "
                    "currency and send it as confirm_amount"
                )
            if checked.get("adjustments"):
                warnings.append("the risk rules change this order; see adjustments")
            return preview(order=checked, warnings=warnings)
        placed = await t.post("/api/orders/manual", body, hints=ORDER_HINTS)
        return applied(order=placed)

    @server.tool(annotations=ORDER)
    async def change_order(
        client_id: Annotated[str, Field(description="an order's client_id from list_orders")],
        reason: OrderReason,
        portfolio_id: PortfolioId = None,
        quantity: Annotated[
            float | None,
            Field(gt=0, description="new number of shares or units; left out: unchanged"),
        ] = None,
        limit_price: Annotated[
            float | None,
            Field(
                gt=0,
                description="new limit in the instrument's money currency; left out: unchanged",
            ),
        ] = None,
        allow_reduce: Annotated[
            bool,
            Field(
                description="accept a smaller order when a risk rule shrinks it. Off: the change is refused"
            ),
        ] = False,
        confirm_amount: ConfirmAmount = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Change the quantity or limit of one of your working manual orders.
        The order is cancelled at the broker and a new one replaces it, after
        every check again. Without confirm=true returns the order as it is
        now and changes nothing."""
        cid = seg(client_id)
        body = drop_none(
            {
                "portfolio_id": portfolio_id,
                "quantity": quantity,
                "limit_price": limit_price,
                "reason": reason,
                "allow_reduce": allow_reduce,
                "confirm_amount": confirm_amount,
            }
        )
        if not confirm:
            current = await _find(t, cid, portfolio_id)
            return preview(
                order=current,
                request=body,
                warnings=["the order is cancelled and replaced by a new order"],
            )
        changed = await t.post(f"/api/orders/{cid}/change", body, hints=ORDER_HINTS)
        return applied(order=changed)

    @server.tool(annotations=ORDER)
    async def cancel_order(
        client_id: Annotated[str, Field(description="an order's client_id from list_orders")],
        reason: OrderReason,
        portfolio_id: PortfolioId = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Cancel one working order of your portfolio (yours or a strategy's).
        Without confirm=true returns the order and cancels nothing."""
        cid = seg(client_id)
        body = drop_none({"portfolio_id": portfolio_id, "reason": reason})
        if not confirm:
            current = await _find(t, cid, portfolio_id)
            return preview(order=current)
        cancelled = await t.post(f"/api/orders/{cid}/cancel", body, hints=ORDER_HINTS)
        return applied(result=cancelled)

    @server.tool(annotations=WRITE)
    async def draft_order(
        ticker: Ticker,
        side: Annotated[Literal["buy", "sell"], Field(description="buy or sell")],
        quantity: Annotated[float, Field(gt=0, description="how many shares or units")],
        reason: OrderReason,
        retry_key: Annotated[
            str,
            Field(
                pattern=r"^[A-Za-z0-9_.:\-]{1,120}$",
                description="the same key returns the draft already made (a safe retry)",
            ),
        ],
        portfolio_id: PortfolioId = None,
        order_type: Annotated[
            Literal["market", "limit"], Field(description="market, or limit with a limit_price")
        ] = "market",
        limit_price: Annotated[
            float | None,
            Field(
                gt=0,
                description="required for a limit order, in the instrument's money currency (pounds, not pence)",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Propose an order without placing it. The server prices it at the
        latest close and checks it. The person approves it in the web app
        with a fresh second factor, and only then is it placed."""
        body = drop_none(
            {
                "portfolio_id": portfolio_id,
                "ticker": ticker,
                "side": side,
                "quantity": quantity,
                "order_type": order_type,
                "limit_price": limit_price,
                "reason": reason,
                "retry_key": retry_key,
            }
        )
        return await t.post("/api/orders/drafts", body, hints=DRAFT_HINTS)

    @server.tool(annotations=READ)
    async def list_order_drafts(
        status: Annotated[
            Literal["pending", "placed", "rejected", "expired", "cancelled"] | None,
            Field(description="only drafts in this state"),
        ] = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your order drafts, newest first: proposed orders waiting for your
        approval in the web app, and what became of the others."""
        return items(
            await t.get(
                "/api/orders/drafts",
                drop_none({"status": status, "limit": limit, "offset": offset}),
            )
        )

    @server.tool(annotations=READ)
    async def list_tickets(
        status: Annotated[
            Literal[
                "awaiting_approval",
                "approved",
                "rejected",
                "expired",
                "submitted",
                "filled",
                "unfilled",
                "cancelled",
                "failed",
            ]
            | None,
            Field(description="only tickets in this state"),
        ] = None,
        portfolio_id: PortfolioId = None,
        tick_id: Annotated[
            str | None, Field(description="only the tickets of this trading run (list_ticks)")
        ] = None,
        shared: Annotated[
            bool, Field(description="also the tickets of portfolios shared with you, to read")
        ] = False,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your order tickets, newest first: the orders a live book decided
        after the close. Approve mode tickets wait for your approval in the
        web app (a fresh second factor, never through MCP). Approved ones are
        sent before the next open."""
        query = drop_none(
            {
                "status": status,
                "portfolio_id": portfolio_id,
                "tick_id": tick_id,
                "shared": shared or None,
                "limit": limit,
                "offset": offset,
            }
        )
        return items(await t.get("/api/tickets", query))

    @server.tool(annotations=READ)
    async def get_ticket(
        ticket_id: Annotated[str, Field(description="a ticket id from list_tickets")],
    ) -> dict[str, Any]:
        """One order ticket: the order, why the book wants it, the rules
        that touched it, and what became of it."""
        return await t.get(f"/api/tickets/{seg(ticket_id)}")


async def _find(t: ToolContext, client_id: str, portfolio_id: str | None) -> Any:
    """The order with ``client_id`` in the portfolio, or ``None``."""
    page = await t.get("/api/orders", drop_none({"portfolio_id": portfolio_id, "limit": 500}))
    for item in page.get("items", []):
        if item.get("client_id") == client_id:
            return item
    return None
