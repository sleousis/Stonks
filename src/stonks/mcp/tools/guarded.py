"""Guarded write tools: strategy status changes and ``run_tick``. Each
needs ``confirm=true``; without it they return a preview and send nothing
mutating."""

# No ``from __future__ import annotations`` (see common.py).

from datetime import date
from typing import Annotated, Any

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from stonks.mcp.client import ApiClient, ApiError
from stonks.mcp.guards import applied, live_trading_state, preview, status_change_preview
from stonks.mcp.tools.common import (
    STATUS_CHANGE,
    STATUS_HINTS,
    TICK,
    AssetClass,
    Confirm,
    Override,
    Reason,
    StrategyId,
    ToolContext,
    drop_none,
    iso,
    seg,
    status_body,
    step_up_refusal,
)

#: What a trading run trades through (``BrokerInfo``). A non-dry-run tick
#: needs it to report a simulated or paper broker and no real-money portfolio.
BROKER_STATUS_PATH = "/api/brokers"


def register(t: ToolContext) -> None:
    server = t.server

    async def change_status(
        strategy_id: str,
        action: str,
        target: str,
        confirm: bool,
        reason: str | None,
        override: bool = False,
    ):
        sid = seg(strategy_id)
        current = await t.get(f"/api/strategies/{sid}")
        if not confirm:
            return status_change_preview(current, target) | {"reason": reason, "override": override}
        if action == "promote":
            raise step_up_refusal("Approving a strategy")
        updated = await t.post(
            f"/api/strategies/{sid}/{action}", status_body(reason, override), hints=STATUS_HINTS
        )
        return applied(previous_status=current.get("status"), strategy=updated)

    @server.tool(annotations=STATUS_CHANGE)
    async def promote_strategy(
        strategy_id: StrategyId,
        confirm: Confirm = False,
        reason: Reason = None,
        override: Override = False,
    ) -> dict[str, Any]:
        """Approve a strategy (status `active`) so trading runs rank and trade it.
        Needs a passing approval check, or override=true with a reason of at
        least 20 characters; the change is audited. Without confirm=true
        returns a preview (current status, survival results, warnings) and
        changes nothing. Approving can start real money, so it needs a fresh
        second factor (STRAT3), which an MCP token never has: with
        confirm=true this tool refuses and points at the web app."""
        return await change_status(strategy_id, "promote", "active", confirm, reason, override)

    @server.tool(annotations=STATUS_CHANGE)
    async def shadow_strategy(
        strategy_id: StrategyId, confirm: Confirm = False, reason: Reason = None
    ) -> dict[str, Any]:
        """Put a strategy on trial: it runs on a test book and is never traded.
        Needs a reason. Without confirm=true returns a preview and changes nothing."""
        return await change_status(strategy_id, "shadow", "shadow", confirm, reason)

    @server.tool(annotations=STATUS_CHANGE)
    async def retire_strategy(
        strategy_id: StrategyId, confirm: Confirm = False, reason: Reason = None
    ) -> dict[str, Any]:
        """Retire a strategy: it stops being ranked or evaluated.
        Needs a reason. Without confirm=true returns a preview and changes nothing."""
        return await change_status(strategy_id, "retire", "retired", confirm, reason)

    @server.tool(annotations=TICK)
    async def run_tick(
        confirm: Confirm = False,
        dry_run: Annotated[
            bool, Field(description="true (default): rank and log only, place no orders")
        ] = True,
        as_of: Annotated[date | None, Field(description="YYYY-MM-DD; default today")] = None,
        tickers: Annotated[
            list[str] | None, Field(description="override [production].universe")
        ] = None,
        asset_class: Annotated[
            AssetClass | None, Field(description="trade this asset class only; default all")
        ] = None,
        scoped: Annotated[
            bool | None,
            Field(
                description="trade only the run's tickers and leave other holdings alone, not even selling them; default true when tickers or asset_class narrow the run"
            ),
        ] = None,
        reason: Reason = None,
    ) -> dict[str, Any]:
        """Queue one trading run (rank active strategies, then trade the winner).
        Dry run by default. Without confirm=true returns a preview and queues
        nothing. A real trading run (dry_run=false) needs a reason, and is refused unless
        GET /api/brokers reports a simulated or paper broker and no portfolio
        that trades real money."""
        body = drop_none(
            {
                "dry_run": dry_run,
                "as_of": iso(as_of),
                "tickers": tickers,
                "asset_class": asset_class,
                "scoped": scoped,
                "reason": reason,
            }
        )
        live = "not checked (dry run)"
        if not dry_run:
            live = await _broker_live_state(t.api)
        if not confirm:
            active = await t.get("/api/strategies", {"status": "active", "limit": 500})
            warnings = []
            if not dry_run and live != "off":
                warnings.append(_live_refusal(live))
            if not active.get("items"):
                warnings.append("no active strategies: the trading run will place no orders")
            return preview(
                request=body,
                universe=tickers or "server default ([production].universe)",
                active_strategies=[s.get("id") for s in active.get("items", [])],
                live_trading=live,
                warnings=warnings,
            )
        if not dry_run and live != "off":
            raise ToolError(_live_refusal(live))
        if not dry_run and not (reason or "").strip():
            raise ToolError("a real trading run places orders: give a reason (it is audited)")
        job = await t.post("/api/ticks", body)
        return applied(job=job)


async def _broker_live_state(api: ApiClient) -> str:
    try:
        info = await api.get(BROKER_STATUS_PATH)
    except ApiError:
        return "unknown"
    return live_trading_state(info)


def _live_refusal(state: str) -> str:
    if state == "on":
        return (
            "refusing a real trading run: it would send real-money orders, through the system "
            "broker or a portfolio's own. This tool cannot trade real money. Start it from the command line or the web app, not through MCP."
        )
    return (
        "refusing a real trading run: the API did not report a simulated or paper broker and no "
        "real-money portfolio, so MCP cannot rule out live trading. Use dry_run=true, or the CLI/UI."
    )
