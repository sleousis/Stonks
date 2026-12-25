"""MCP resources: every portfolio the user owns (REQ-API-MCP-17).

``stonks://portfolios`` lists them with the address of each one's summary,
``stonks://portfolios/{portfolio_id}/summary`` is one of them, and
``stonks://portfolio/summary`` is the default one. Each says PAPER or LIVE.
A portfolio that is not the user's is "not found", as everywhere. A token
whose tool groups leave out :data:`GATE_TOOL` gets no resources either: they
show the same data.
"""

# No ``from __future__ import annotations`` (see tools/common.py).

import json
from typing import Any, Literal

from mcp.server.mcpserver.exceptions import ResourceError, ToolError

from stonks.mcp.tools.common import ToolContext, seg

LIST_URI = "stonks://portfolios"
SUMMARY_URI = "stonks://portfolios/{portfolio_id}/summary"
DEFAULT_URI = "stonks://portfolio/summary"
#: The tool that reads the same data, so its tool group decides here too.
GATE_TOOL = "get_portfolio"
_JSON = "application/json"
#: The API's page cap: far over the portfolios one person may hold.
_PAGE = 200


def trading(view: dict[str, Any]) -> Literal["PAPER", "LIVE"]:
    """PAPER or LIVE in words. An answer without the flag counts as LIVE:
    real money is never shown as paper by mistake."""
    return "PAPER" if view.get("live") is False else "LIVE"


def _summary(view: dict[str, Any], portfolio_id: str | None) -> dict[str, Any]:
    out: dict[str, Any] = {} if portfolio_id is None else {"portfolio_id": portfolio_id}
    out["trading"] = trading(view)
    for key in (
        "mode",
        "live",
        "taken_at",
        "tick_id",
        "currency",
        "cash",
        "positions_value",
        "total_value",
    ):
        out[key] = view.get(key)
    out["positions"] = [
        {k: pos.get(k) for k in ("ticker", "quantity", "market_value", "weight")}
        for pos in view.get("positions") or []
    ]
    return out


def register_resources(t: ToolContext) -> None:
    async def read(path: str, params: dict[str, Any] | None = None) -> Any:
        try:
            return await t.get(path, params)
        except ToolError as exc:  # its text is safe to show, a crash's is not
            raise ResourceError(str(exc)) from None

    @t.server.resource(
        DEFAULT_URI,
        name="portfolio_summary",
        description="Your default portfolio: PAPER or LIVE, cash, total value and positions",
        mime_type=_JSON,
    )
    async def portfolio_summary() -> str:
        return json.dumps(_summary(await read("/api/portfolio"), None))

    @t.server.resource(
        LIST_URI,
        name="portfolios",
        description="Every portfolio you own: PAPER or LIVE, and the address of its summary",
        mime_type=_JSON,
    )
    async def portfolios() -> str:
        rows: list[dict[str, Any]] = []
        while True:
            page = await read(
                "/api/portfolios/trading-modes", {"limit": _PAGE, "offset": len(rows)}
            )
            rows += page["items"]
            if len(page["items"]) < _PAGE:
                break
        items = [
            {
                "portfolio_id": row["portfolio_id"],
                "name": row.get("name"),
                "is_default": row.get("is_default"),
                "trading": trading(row),
                "mode": row.get("mode"),
                "live": row.get("live"),
                "uri": SUMMARY_URI.format(portfolio_id=row["portfolio_id"]),
            }
            for row in rows
        ]
        return json.dumps({"items": items})

    @t.server.resource(
        SUMMARY_URI,
        name="portfolio_summary_by_id",
        description="One of your portfolios (stonks://portfolios lists them): PAPER or LIVE, "
        "cash, total value and positions",
        mime_type=_JSON,
    )
    async def portfolio_summary_by_id(portfolio_id: str) -> str:
        try:
            pid = seg(portfolio_id)
        except ToolError as exc:
            raise ResourceError(str(exc)) from None
        return json.dumps(_summary(await read("/api/portfolio", {"portfolio_id": pid}), pid))
