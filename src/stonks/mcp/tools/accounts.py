"""Account tools (open sign-up): your own quota use, and for admins the
accounts made by sign-up. Read only: approving, deleting and changing
limits stay in the console and the shell (``stonks users``), where a
person sees what they change."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from pydantic import Field

from stonks.mcp.tools.common import READ, Limit, Offset, ToolContext, drop_none, items


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def get_my_quotas() -> dict[str, Any]:
        """Your use today against your limits: lab runs, data credits,
        alerts, assistant messages, data exports, portfolios and strategy
        follows. A null limit means
        none."""
        return {"quotas": await t.get("/api/account/quotas")}

    @server.tool(annotations=READ)
    async def list_signups(
        approval: Annotated[
            Literal["pending", "approved"] | None,
            Field(description="pending: only accounts waiting for an admin"),
        ] = None,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Admins: the accounts people made by signing up, with when they
        signed up, whether their email is confirmed and whether they wait
        for approval. Needs users.read."""
        query = drop_none(
            {"origin": "self", "approval": approval, "limit": limit, "offset": offset}
        )
        return items(await t.get("/api/auth/users", query))
