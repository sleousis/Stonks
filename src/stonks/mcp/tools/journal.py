"""Round-trip journal tools (roadmap 23.3): reads only. Reviewing trades and
editing playbooks happen in the console or the CLI."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from pydantic import Field

from stonks.mcp.tools.common import (
    READ,
    Limit,
    Offset,
    PortfolioId,
    ShortLimit,
    ToolContext,
    drop_none,
)

Day = Annotated[str | None, Field(description="YYYY-MM-DD")]
Origin = Annotated[
    Literal["strategy", "manual"] | None, Field(description="strategy or manual orders")
]
By = Annotated[
    Literal[
        "all",
        "sleeve",
        "origin",
        "ticker",
        "side",
        "exit_trigger",
        "tag",
        "mistake",
        "playbook",
        "plan",
    ],
    Field(description="how to group the trades"),
]


Instrument = Annotated[str | None, Field(description="only this instrument, e.g. AAPL.US")]
Tag = Annotated[str | None, Field(description="only trades you gave this tag")]
Mistake = Annotated[str | None, Field(description="only trades you tagged with this mistake")]
Playbook = Annotated[str | None, Field(description="only trades of this playbook (list_playbooks)")]
Plan = Annotated[
    Literal["followed", "broke", "not_said"] | None,
    Field(description="whether the plan was followed"),
]
Series = Annotated[
    Literal["paper", "live"] | None,
    Field(description="only trades entered on paper, or once the portfolio traded real money"),
]
Side = Annotated[Literal["long", "short"] | None, Field(description="only long or short trades")]
Outcome = Annotated[
    Literal["win", "loss"] | None, Field(description="only closed trades that won, or lost")
]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_round_trips(
        status: Annotated[
            Literal["all", "open", "closed"], Field(description="all, open or closed")
        ] = "all",
        sleeve: Annotated[str | None, Field(description="one strategy id, or manual")] = None,
        origin: Origin = None,
        ticker: Instrument = None,
        since: Day = None,
        until: Day = None,
        tag: Tag = None,
        mistake: Mistake = None,
        playbook_id: Playbook = None,
        plan: Plan = None,
        series: Series = None,
        side: Side = None,
        outcome: Outcome = None,
        sort: Annotated[
            Literal["pnl", "held", "entered", "r"] | None,
            Field(
                description="sort by P&L, holding time, entry day or R; default open first, then newest exit"
            ),
        ] = None,
        dir: Annotated[
            Literal["asc", "desc"], Field(description="asc or desc, with sort")
        ] = "desc",
        portfolio_id: PortfolioId = None,
        limit: ShortLimit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your round trips built from fills, open first then newest exit
        first: entry and exit, holding days, P&L, adverse and favourable
        excursion, R multiple (when a stop is known), exit efficiency, and
        your tags, mistakes and playbook."""
        query = drop_none(
            {
                "status": status,
                "sleeve": sleeve,
                "origin": origin,
                "ticker": ticker,
                "since": since,
                "until": until,
                "tag": tag,
                "mistake": mistake,
                "plan": plan,
                "playbook_id": playbook_id,
                "series": series,
                "side": side,
                "outcome": outcome,
                "sort": sort,
                "dir": dir,
                "portfolio_id": portfolio_id,
                "limit": limit,
                "offset": offset,
            }
        )
        return await t.get("/api/journal/trades", params=query)

    @server.tool(annotations=READ)
    async def get_round_trip(
        trade_id: Annotated[int, Field(ge=1, description="the id of the opening fill")],
        portfolio_id: PortfolioId = None,
    ) -> dict[str, Any]:
        """One trade with every leg (each partial exit) and its review."""
        return await t.get(
            f"/api/journal/trades/{trade_id}", params=drop_none({"portfolio_id": portfolio_id})
        )

    @server.tool(annotations=READ)
    async def get_pnl_calendar(
        since: Day = None,
        until: Day = None,
        sleeve: Annotated[str | None, Field(description="one strategy id, or manual")] = None,
        origin: Origin = None,
        ticker: Instrument = None,
        tag: Tag = None,
        mistake: Mistake = None,
        playbook_id: Playbook = None,
        plan: Plan = None,
        series: Series = None,
        side: Side = None,
        outcome: Outcome = None,
        portfolio_id: PortfolioId = None,
    ) -> dict[str, Any]:
        """Realised P&L of closed trades by exit day, with weekly and
        monthly totals, in the portfolio's base currency."""
        query = drop_none(
            {
                "since": since,
                "until": until,
                "sleeve": sleeve,
                "origin": origin,
                "ticker": ticker,
                "tag": tag,
                "mistake": mistake,
                "playbook_id": playbook_id,
                "plan": plan,
                "series": series,
                "side": side,
                "outcome": outcome,
                "portfolio_id": portfolio_id,
            }
        )
        return await t.get("/api/journal/calendar", params=query)

    @server.tool(annotations=READ)
    async def get_journal_breakdown(
        by: By = "all",
        since: Day = None,
        until: Day = None,
        sleeve: Annotated[str | None, Field(description="one strategy id, or manual")] = None,
        origin: Origin = None,
        ticker: Instrument = None,
        tag: Tag = None,
        mistake: Mistake = None,
        playbook_id: Playbook = None,
        plan: Plan = None,
        series: Series = None,
        side: Side = None,
        outcome: Outcome = None,
        portfolio_id: PortfolioId = None,
    ) -> dict[str, Any]:
        """Win rate, P&L, profit factor, average R and exit efficiency per
        group: by sleeve, tag, mistake, playbook, or followed versus broke
        plan."""
        query = drop_none(
            {
                "by": by,
                "since": since,
                "until": until,
                "sleeve": sleeve,
                "origin": origin,
                "ticker": ticker,
                "tag": tag,
                "mistake": mistake,
                "playbook_id": playbook_id,
                "plan": plan,
                "series": series,
                "side": side,
                "outcome": outcome,
                "portfolio_id": portfolio_id,
            }
        )
        return await t.get("/api/journal/breakdown", params=query)

    @server.tool(annotations=READ)
    async def list_playbooks(
        include_archived: Annotated[
            bool, Field(description="also list the playbooks you archived")
        ] = False,
        limit: Limit = 100,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Your playbooks: the setups you trade, with their rules."""
        return await t.get(
            "/api/journal/playbooks",
            params={"include_archived": include_archived, "limit": limit, "offset": offset},
        )
