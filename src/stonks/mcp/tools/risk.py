"""Live risk monitoring tools (BL-47): read-only, scoped to your portfolios
by the API."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any

from pydantic import Field

from stonks.mcp.tools.common import READ, ToolContext, add_alias, drop_none

Day = Annotated[str | None, Field(description="YYYY-MM-DD")]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def get_live_risk(portfolio_id: str | None = None) -> dict[str, Any]:
        """One of your portfolios on its latest trading day: one-day 95% and
        99% VaR and expected shortfall (fractions of value, loss positive),
        the rolling VaR violation ratio (1.0 is right, outside 0.5 to 1.5
        means the risk model is off) with its Kupiec p-value, and per
        strategy sleeve the same plus the alpha-decay check against the
        backtest's IR."""
        return await t.get("/api/risk/live", params=drop_none({"portfolio_id": portfolio_id}))

    @server.tool(annotations=READ)
    async def get_portfolio_greeks(portfolio_id: str | None = None) -> dict[str, Any]:
        """The summed option Greeks of one of your portfolios in its base
        currency, in total and per underlying: dollar delta (shares
        included), dollar gamma per 1% move, vega per vol point and theta
        per day. Positions that cannot be priced are in ``unknown`` and not
        in the sums."""
        return await t.get("/api/risk/greeks", params=drop_none({"portfolio_id": portfolio_id}))

    @server.tool(annotations=READ)
    async def list_risk_snapshots(
        portfolio_id: str | None = None,
        strategy_id: Annotated[
            str | None, Field(description="one strategy's sleeve; default the whole portfolio")
        ] = None,
        since: Day = None,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Daily risk snapshots of one of your portfolios, newest first:
        VaR, ES, the day's hypothetical return, violations and decay."""
        query = drop_none(
            {
                "portfolio_id": portfolio_id,
                "strategy_id": strategy_id,
                "since": since,
                "limit": limit,
                "offset": offset,
            }
        )
        return await t.get("/api/risk/snapshots", params=query)

    @server.tool(annotations=READ)
    async def list_intraday_snapshots(
        portfolio_id: str | None = None,
        day: Annotated[
            str | None, Field(description="YYYY-MM-DD; default the latest day with rows")
        ] = None,
        strategy_id: Annotated[
            str | None, Field(description="one strategy's sleeve; default the whole portfolio")
        ] = None,
        all_books: Annotated[
            bool, Field(description="every book: the whole portfolio and each sleeve")
        ] = False,
        limit: Annotated[int, Field(ge=1, le=200)] = 50,
        offset: Annotated[int, Field(ge=0)] = 0,
    ) -> dict[str, Any]:
        """Intraday P&L and risk snapshots of one of your portfolios for one
        day, newest first, one every few minutes of the session: realised
        and unrealised P&L at the latest prices, fees, the day's return, the
        drawdown from the day's high, gross and net exposure, and how many
        held names had a stale or missing mark. `note` says so in one
        sentence while intraday P&L is turned off."""
        query = drop_none(
            {
                "portfolio_id": portfolio_id,
                "day": day,
                "strategy_id": strategy_id,
                "all_books": all_books or None,
                "limit": limit,
                "offset": offset,
            }
        )
        return await t.get("/api/risk/intraday", params=query)

    add_alias(t, get_live_risk, READ)
    add_alias(t, list_risk_snapshots, READ)
