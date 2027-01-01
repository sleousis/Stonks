"""Broker-connection tools: read-only listings, plus a guarded manual sync.
Connecting, linking and removing a broker stay in the console (they handle
credentials, and later need a fresh second factor)."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any

from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import READ, Confirm, Limit, Offset, ToolContext, items, seg

#: Reads from the broker (read-only there) and overwrites today's synced
#: snapshot of the linked portfolios; repeating it converges.
SYNC = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=True
)


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_connections(
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your broker connections: provider, status, last sync and error.
        Never includes credentials."""
        return items(await t.get("/api/connections", {"limit": limit, "offset": offset}))

    @server.tool(annotations=READ)
    async def get_connection_accounts(
        connection_id: Annotated[
            str, Field(description="a broker connection id from list_connections")
        ],
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """External accounts on one of your connections, each with the
        portfolio that mirrors it (null when not linked)."""
        return items(
            await t.get(
                f"/api/connections/{seg(connection_id)}/accounts",
                {"limit": limit, "offset": offset},
            )
        )

    @server.tool(annotations=SYNC)
    async def sync_connection(
        connection_id: Annotated[
            str, Field(description="a broker connection id from list_connections")
        ],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Sync one of your connections now: read balances, positions and
        activity from the provider (read-only there) into the linked broker
        portfolios. Without confirm=true returns a preview and syncs nothing."""
        cid = seg(connection_id)
        connection = await t.get(f"/api/connections/{cid}")
        if not confirm:
            return preview(
                connection=connection,
                warnings=[
                    f"reads from {connection.get('provider')} (read-only at the provider) and "
                    "replaces today's synced snapshot of every linked portfolio"
                ],
            )
        result = await t.post(f"/api/connections/{cid}/sync")
        return applied(result=result)

    @server.tool(annotations=SYNC)
    async def sync_all_connections(confirm: Confirm = False) -> dict[str, Any]:
        """Sync every one of your connections now (read-only at the
        providers). The answer lists the syncs that worked under ok and the
        connections that could not sync under failed, each with a reason.
        Without confirm=true returns a preview and syncs nothing."""
        connections = items(await t.get("/api/connections"))["items"]
        if not confirm:
            return preview(
                connections=connections,
                warnings=[
                    "reads from every connected provider (read-only there) and replaces "
                    "today's synced snapshot of every linked portfolio"
                ],
            )
        result = await t.post("/api/connections/sync")
        return applied(result=result)
