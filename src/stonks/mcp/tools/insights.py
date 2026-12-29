"""Portfolio insight tools (roadmap 15.4): read-only views of one of your
portfolios, synced broker accounts included, plus admin totals."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any

from pydantic import Field

from stonks.insights.models import Period
from stonks.insights.period_report import PERIOD_PATTERN
from stonks.mcp.tools.common import READ, PortfolioId, RouteRead, ToolContext, register_route_reads

ROUTE_READS: tuple[RouteRead, ...] = (
    RouteRead(
        "get_insights_totals",
        "/api/insights/totals",
        "Admins only: asset-class allocation and exposure summed over every active portfolio "
        "(no tickers, no per-person numbers).",
    ),
)

Benchmark = Annotated[
    str | None,
    Field(
        max_length=32,
        pattern=r"^[A-Za-z0-9_.\-]+$",
        description="ticker beta is measured against; default SPY.US",
    ),
]


def register(t: ToolContext) -> None:
    register_route_reads(t, ROUTE_READS)
    server = t.server

    @server.tool(annotations=READ)
    async def get_insights(
        portfolio_id: PortfolioId = None, benchmark: Benchmark = None
    ) -> dict[str, Any]:
        """Insights for one of your portfolios (a synced broker account too):
        allocation by asset class, sector, currency and ticker; exposure
        (gross, net, beta); P&L over 1d, 1w, 1m, 3m, ytd, 1y and since
        inception, each beside the benchmark over the same dates; risk
        (volatility, drawdown, VaR, concentration). ``returns`` and every
        ``twr_label`` name the method (TWR or MWR), the dates and
        "annualized" when the figure is per year: quote them with it."""
        return await t.get("/api/insights", {"portfolio_id": portfolio_id, "benchmark": benchmark})

    @server.tool(annotations=READ)
    async def get_period_report(
        period: Annotated[
            str,
            Field(
                pattern=PERIOD_PATTERN,
                description="a month (2026-03), a quarter (2026-Q1) or a year (2026)",
            ),
        ],
        portfolio_id: PortfolioId = None,
        benchmark: Benchmark = None,
    ) -> dict[str, Any]:
        """One of your portfolios over a month, quarter or year: TWR and MWR
        with their dates, the benchmark over the same dates, net flows,
        realised and unrealised P&L, fees, dividends, largest drawdown."""
        query = {"portfolio_id": portfolio_id, "period": period, "benchmark": benchmark}
        return await t.get("/api/insights/period-report", query)

    @server.tool(annotations=READ)
    async def get_value_change(
        period: Annotated[
            Period, Field(description="the same periods as get_insights; default since the start")
        ] = "inception",
        portfolio_id: PortfolioId = None,
    ) -> dict[str, Any]:
        """Why the value of one of your portfolios changed: price moves,
        currency, trades, dividends, costs, other cash, deposits and what is
        ``unexplained``, in total and per holding. ``parts`` add up to
        ``change``. ``gain`` leaves deposits and withdrawals out: quote it
        when asked what was earned, and never call a deposit a gain. It is
        null when a deposit has no exchange rate: then quote no gain. Say so
        when ``unexplained`` is not small."""
        query = {"portfolio_id": portfolio_id, "period": period}
        return await t.get("/api/insights/value-change", query)

    @server.tool(annotations=READ)
    async def get_strategy_returns(portfolio_id: PortfolioId = None) -> dict[str, Any]:
        """Each strategy one of your portfolios follows: its own
        time-weighted return, yearly return (over a year or more), Sharpe
        ratio and worst drop."""
        return await t.get("/api/insights/strategy-returns", {"portfolio_id": portfolio_id})

    @server.tool(annotations=READ)
    async def get_look_through(
        portfolio_id: PortfolioId = None,
        top: Annotated[int, Field(ge=1, le=100, description="single names to list")] = 20,
    ) -> dict[str, Any]:
        """Look-through exposure of one of your portfolios: each held fund
        (an ETF) split into what it holds, then summed by sector, country
        and single name. Your real Apple weight counts AAPL plus its share
        of SPY and QQQ. Funds without a holdings list stay whole, and a
        list older than 120 days is marked ``stale``."""
        return await t.get("/api/insights/look-through", {"portfolio_id": portfolio_id, "top": top})

    @server.tool(annotations=READ)
    async def get_behaviour_report(
        portfolio_id: PortfolioId = None,
        since: Annotated[
            str | None,
            Field(pattern=r"^\d{4}-\d{2}-\d{2}$", description="YYYY-MM-DD; first day to include"),
        ] = None,
    ) -> dict[str, Any]:
        """How you trade by hand in one of your portfolios: manual and synced
        broker trades as round trips, with P&L by holding time and weekday,
        win rate, the disposition effect, overtrading, revenge trades after
        a loss, and what trading against the active strategies cost."""
        query = {"portfolio_id": portfolio_id, "since": since}
        return await t.get("/api/insights/behaviour", {k: v for k, v in query.items() if v})

    @server.tool(annotations=READ)
    async def get_strategy_agreement(portfolio_id: PortfolioId = None) -> dict[str, Any]:
        """For each holding of one of your portfolios: whether each active
        strategy's latest signal agrees or disagrees with it, and why."""
        return await t.get("/api/insights/agreement", {"portfolio_id": portfolio_id})
