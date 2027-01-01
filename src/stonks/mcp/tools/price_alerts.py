"""Price alert tools (roadmap 20.2): your own rules on a ticker or a
watchlist, and when they fired. Creating and changing a rule is a small
write. Deleting one needs ``confirm=true``."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import (
    EDIT,
    READ,
    WRITE,
    Confirm,
    Limit,
    Offset,
    ToolContext,
    drop_none,
    items,
    seg,
)

#: Deletes a rule for good.
DELETE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)

Level = Annotated[float | None, Field(gt=0, description="the price to watch (crossings)")]
Pct = Annotated[float | None, Field(gt=0, le=1000, description="percent move, either way")]
Window = Annotated[
    int | None, Field(ge=1, le=365, description="calendar days the move is measured over")
]

DaysAhead = Annotated[
    int | None,
    Field(ge=1, le=30, description="event conditions: calendar days before the event"),
]

Trigger = Annotated[
    Literal["once", "every"] | None,
    Field(description="once (default) turns the alert off after it fires; every fires again"),
]
Cooldown = Annotated[
    int | None, Field(ge=0, le=8760, description="every: hours between firings (default 24)")
]
Rearm = Annotated[
    float | None,
    Field(
        ge=0,
        le=50,
        description="percent the price must move back past the level before a crossing fires again (default 0.5)",
    ),
]
Ends = Annotated[str | None, Field(description="the last day checked, YYYY-MM-DD")]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_price_alerts(limit: Limit = 100, offset: Offset = 0) -> dict[str, Any]:
        """Your price alert rules, with the price each last saw per ticker."""
        return items(await t.get("/api/price-alerts", {"limit": limit, "offset": offset}))

    @server.tool(annotations=READ)
    async def list_price_alert_events(
        rule_id: Annotated[
            str | None, Field(description="only the events of this price alert (its id)")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """When your price alerts fired, newest first."""
        query = drop_none({"rule_id": rule_id, "limit": limit, "offset": offset})
        return items(await t.get("/api/price-alerts/events", query))

    @server.tool(annotations=WRITE)
    async def create_price_alert(
        condition: Annotated[
            Literal[
                "crosses_above",
                "crosses_below",
                "moves_pct",
                "earnings_within",
                "ex_dividend_within",
            ],
            Field(
                description="crosses_above or crosses_below a level, moves_pct, or"
                " earnings_within or ex_dividend_within days_ahead days"
            ),
        ],
        ticker: Annotated[str | None, Field(description="one instrument id, e.g. AAPL.US")] = None,
        watchlist_id: Annotated[
            str | None, Field(description="or every ticker of one of your watchlists")
        ] = None,
        level: Level = None,
        pct: Pct = None,
        window_days: Window = None,
        days_ahead: DaysAhead = None,
        name: Annotated[
            str | None,
            Field(max_length=80, description="a label of your own; default made from the rule"),
        ] = None,
        rearm_pct: Rearm = None,
        trigger_mode: Trigger = None,
        cooldown_hours: Cooldown = None,
        expires_on: Ends = None,
        if_no_prices: Annotated[
            Literal["refuse", "fetch", "save"] | None,
            Field(
                description="a ticker with no daily prices yet: refuse (default), fetch them"
                " in a job, or save anyway"
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Create a price alert on a ticker or one of your watchlists. It is
        checked on daily closes, not real-time prices, once the close is
        stored (check_minutes_after_close in the answer), and sent through
        your notification channels (push, email, Telegram) with your quiet hours. It fires
        once and turns itself off unless trigger_mode is every. An event
        condition reads the earnings and dividend calendars instead."""
        body = drop_none(
            {
                "condition": condition,
                "ticker": ticker,
                "watchlist_id": watchlist_id,
                "level": level,
                "pct": pct,
                "window_days": window_days,
                "days_ahead": days_ahead,
                "name": name,
                "rearm_pct": rearm_pct,
                "trigger_mode": trigger_mode,
                "cooldown_hours": cooldown_hours,
                "expires_on": expires_on,
                "if_no_prices": if_no_prices,
            }
        )
        return await t.post("/api/price-alerts", body)

    @server.tool(annotations=EDIT)
    async def update_price_alert(
        alert_id: Annotated[str, Field(description="a price alert id from list_price_alerts")],
        level: Level = None,
        pct: Pct = None,
        window_days: Window = None,
        days_ahead: DaysAhead = None,
        name: Annotated[
            str | None, Field(max_length=80, description="the new label; left out: unchanged")
        ] = None,
        enabled: Annotated[
            bool | None,
            Field(description="true switches the alert on, false off; left out: unchanged"),
        ] = None,
        rearm_pct: Rearm = None,
        trigger_mode: Trigger = None,
        cooldown_hours: Cooldown = None,
        expires_on: Ends = None,
    ) -> dict[str, Any]:
        """Change a price alert's thresholds, name, how often it fires or its
        end date, or switch it on or off."""
        body = drop_none(
            {
                "level": level,
                "pct": pct,
                "window_days": window_days,
                "days_ahead": days_ahead,
                "name": name,
                "rearm_pct": rearm_pct,
                "enabled": enabled,
                "trigger_mode": trigger_mode,
                "cooldown_hours": cooldown_hours,
                "expires_on": expires_on,
            }
        )
        return await t.patch(f"/api/price-alerts/{seg(alert_id)}", body)

    @server.tool(annotations=DELETE)
    async def delete_price_alert(
        alert_id: Annotated[str, Field(description="a price alert id from list_price_alerts")],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Delete one of your price alerts. Without confirm=true returns the
        rule and deletes nothing."""
        aid = seg(alert_id)
        if not confirm:
            rule = await t.get(f"/api/price-alerts/{aid}")
            return preview(rule=rule)
        await t.delete(f"/api/price-alerts/{aid}")
        return applied(deleted=aid)
