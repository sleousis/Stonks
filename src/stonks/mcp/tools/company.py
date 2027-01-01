"""Company figures: the stored accounts, insider trades, analyst views and
largest holders of one company, each with its date and source. Asked for a
past day, they give what was known on that day. Reads only."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from pydantic import Field

from stonks.mcp.tools.common import READ, IsoDate, Ticker, ToolContext, iso, seg

KnownOn = Annotated[
    IsoDate | None,
    Field(description="YYYY-MM-DD: only what was known on that day; default: all stored now"),
]
Rows = Annotated[int, Field(ge=1, le=100, description="most rows")]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def get_company_statements(
        ticker: Ticker,
        statement: Annotated[
            Literal["income_statement", "balance_sheet", "cash_flow_statement"],
            Field(description="which of the three accounts"),
        ] = "income_statement",
        frequency: Annotated[Literal["A", "Q"], Field(description="A years, Q quarters")] = "A",
        lines: Annotated[
            Literal["main", "all"], Field(description="main lines or every stored line")
        ] = "main",
        limit: Annotated[int, Field(ge=1, le=40, description="most periods")] = 4,
        as_of: KnownOn = None,
    ) -> dict[str, Any]:
        """A company's stored accounts: income statement, balance sheet or
        cash flow, newest period first. Amounts are in the period's currency.
        ``sources`` says which filing or provider each line came from, and
        ``failed_checks`` (from the latest audit, also for a past day) marks
        a period to read with care. Nothing stored:
        ``missing`` and ``note`` say why, so never fill the gap yourself."""
        return await t.get(
            f"/api/market/instruments/{seg(ticker)}/statements",
            {
                "statement": statement,
                "frequency": frequency,
                "lines": lines,
                "limit": limit,
                "as_of": iso(as_of),
            },
        )

    @server.tool(annotations=READ)
    async def get_company_insiders(
        ticker: Ticker, limit: Rows = 20, as_of: KnownOn = None
    ) -> dict[str, Any]:
        """What a company's officers, directors and large owners bought and
        sold, newest first. ``recent`` sums the market purchases and sales of
        the last 90 days. Awards, option exercises and tax payments are not a
        choice to buy or sell. ``missing`` says why there is nothing."""
        return await t.get(
            f"/api/market/instruments/{seg(ticker)}/insiders",
            {"limit": limit, "as_of": iso(as_of)},
        )

    @server.tool(annotations=READ)
    async def get_company_analysts(ticker: Ticker, as_of: KnownOn = None) -> dict[str, Any]:
        """Analyst ratings and the average price target of a company, newest
        first, and the earnings and revenue estimates of the coming periods,
        each with the day Stonks saw it. The provider names no currency for
        its estimates. ``missing`` says why there is nothing."""
        return await t.get(f"/api/market/instruments/{seg(ticker)}/analysts", {"as_of": iso(as_of)})

    @server.tool(annotations=READ)
    async def get_company_holders(
        ticker: Ticker,
        kind: Annotated[
            Literal["institution", "fund"] | None, Field(description="default: both")
        ] = None,
        limit: Rows = 20,
        as_of: KnownOn = None,
    ) -> dict[str, Any]:
        """The largest institutions and funds that hold a company's shares, by
        percent of the company. ``report_date`` is the period end each one
        reported, so holdings may have changed since. ``missing`` says why
        there is nothing."""
        return await t.get(
            f"/api/market/instruments/{seg(ticker)}/holders",
            {"kind": kind, "limit": limit, "as_of": iso(as_of)},
        )
