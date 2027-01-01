"""Read tools: GETs only (``READ`` annotation).

A parameterless route is a :class:`RouteRead` row in :data:`ROUTE_READS`;
a route with query or path parameters is one small function in
:func:`register`.
"""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from pydantic import Field

from stonks.ingest.quality_config import QuarantineReason
from stonks.mcp.curves import without_curves
from stonks.mcp.tools.common import (
    READ,
    AlertCategory,
    AssetClass,
    IsoDate,
    JobId,
    JobStatus,
    Limit,
    Offset,
    PortfolioId,
    RouteRead,
    Since,
    StrategyId,
    StrategyStatus,
    Ticker,
    ToolContext,
    iso,
    items,
    page_of_list,
    register_route_reads,
    seg,
)

ROUTE_READS: tuple[RouteRead, ...] = (
    RouteRead(
        "backfill_status",
        "/api/ingest/backfill/status",
        "Progress of the full EODHD backfill (admins): per phase units done, failed, "
        "waiting to retry and left, today's calls, the days left at the daily budget, and "
        "whether the backfill inside the app is running or paused.",
    ),
    RouteRead(
        "get_api_health", "/api/health", "Check that the Stonks API is up and report its version."
    ),
    RouteRead(
        "list_survival_tests",
        "/api/lab/survival-tests",
        "Every survival test a lab run can name (the ids survival_tests takes), with what "
        "it checks and its options schema (the keys test_options takes).",
    ),
    RouteRead(
        "list_lab_objectives",
        "/api/lab/objectives",
        "Every objective a lab run can score trials with (the names objective takes), "
        "with a label and what it measures.",
    ),
    RouteRead(
        "list_lab_tuners",
        "/api/lab/tuners",
        "Every tuner a lab run can search with (the names tuner takes), with a label and "
        "the options schema of each.",
    ),
    RouteRead(
        "list_forecasters",
        "/api/lab/forecasters",
        "Every forecasting model a lab run can name in model: licence, cutoff, inputs "
        "(closes or OHLCV), whether it is installed on this server and whether its weights "
        "are in the local cache.",
    ),
    RouteRead(
        "list_survival_presets",
        "/api/lab/survival-presets",
        "The named survival suites (`quick`, `standard`, `promotion`) and the tests in each.",
    ),
    RouteRead(
        "whoami",
        "/api/auth/me",
        "Who this MCP server acts as: the token's user, role and scopes. Every tool does "
        "only what that user may do.",
    ),
    RouteRead(
        "get_portfolio_totals",
        "/api/portfolio/totals",
        "Admins only: cash and value summed across every active portfolio (no holdings).",
    ),
    RouteRead(
        "get_risk_policy",
        "/api/risk/policy",
        "The [production.risk] limits applied between a strategy's orders and the broker "
        "(max weights, order caps, ...).",
    ),
    RouteRead(
        "get_broker",
        "/api/brokers",
        "The broker trading runs trade through: kind (simulated/alpaca), paper, "
        "allow_live and whether credentials are configured (keys are never shown). "
        "trades_real_money says whether a trading run now sends real-money orders, through it "
        "or a portfolio's own broker (real_money_books counts those). Null: unknown. Read-only.",
    ),
    RouteRead(
        "list_sources",
        "/api/sources",
        "Market-data sources a data update can name, which is the default, and whether each "
        "is configured.",
    ),
    RouteRead(
        "list_cost_models",
        "/api/lab/cost-models",
        "Transaction-cost presets run_backtest accepts as cost_model, with their settings.",
    ),
)


def register(t: ToolContext) -> None:
    register_route_reads(t, ROUTE_READS)
    server = t.server

    @server.tool(annotations=READ)
    async def get_portfolio(portfolio_id: PortfolioId = None) -> dict[str, Any]:
        """Current portfolio: cash, positions valued at the latest stored closes,
        weights and total value, from the latest snapshot."""
        return await t.get("/api/portfolio", {"portfolio_id": portfolio_id})

    @server.tool(annotations=READ)
    async def list_portfolio_snapshots(
        portfolio_id: PortfolioId = None, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        """Portfolio history: one snapshot per trading run, newest first."""
        return await t.get(
            "/api/portfolio/snapshots",
            {"portfolio_id": portfolio_id, "limit": limit, "offset": offset},
        )

    @server.tool(annotations=READ)
    async def list_strategies(
        status: Annotated[
            StrategyStatus | None,
            Field(description="only strategies with this status; default all"),
        ] = None,
        q: Annotated[
            str | None, Field(description="case-insensitive substring of the id or class path")
        ] = None,
        created_by: Annotated[
            str | None, Field(description="only strategies this person made (their user id)")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Registered strategies (id, class, params, status), optionally by status
        or a search term."""
        return await t.get(
            "/api/strategies",
            {"status": status, "q": q, "created_by": created_by, "limit": limit, "offset": offset},
        )

    @server.tool(annotations=READ)
    async def get_strategy(strategy_id: StrategyId) -> dict[str, Any]:
        """One registered strategy with its survival-test reports (pass/fail and metrics)."""
        return await t.get(f"/api/strategies/{seg(strategy_id)}")

    @server.tool(annotations=READ)
    async def get_strategy_history(strategy_id: StrategyId) -> dict[str, Any]:
        """A strategy's audited status changes (actor, reason, override, approval
        check result), oldest first."""
        return items(await t.get(f"/api/strategies/{seg(strategy_id)}/history", {"limit": 500}))

    @server.tool(annotations=READ)
    async def search_instruments(
        q: Annotated[str | None, Field(description="substring of id or name")] = None,
        asset_class: Annotated[
            AssetClass | None, Field(description="only this asset class; default all")
        ] = None,
        exchange: Annotated[str | None, Field(description="exchange code, e.g. US")] = None,
        include_delisted: Annotated[
            bool, Field(description="also search names no longer traded")
        ] = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Search instruments in the lake by id/name, best match first (exact
        id, then the code before the dot, id prefix, name prefix, substring).
        Delisted names are left out unless include_delisted."""
        return await t.get(
            "/api/market/instruments",
            {
                "q": q,
                "asset_class": asset_class,
                "exchange": exchange,
                "include_delisted": include_delisted,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def list_listings(
        as_of: Annotated[IsoDate, Field(description="the day to answer for")],
        exchange: Annotated[
            str | None, Field(description="venue (NYSE) or ticker exchange code (US)")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """The instruments listed on a past day, names delisted since
        included and names listed later left out. listed_from null means the
        listing day is unknown and the name counts as listed."""
        return await t.get(
            "/api/market/listings",
            {"as_of": iso(as_of), "exchange": exchange, "limit": limit, "offset": offset},
        )

    @server.tool(annotations=READ)
    async def list_indices() -> dict[str, Any]:
        """Market indices to take tickers from: every index stored in the
        lake with its member count today (stored true), then the indices a
        source can fetch (stored false: fetch_index stores them once)."""
        return items(await t.get("/api/market/indices"))

    @server.tool(annotations=READ)
    async def get_index_members(
        index_id: Annotated[str, Field(description="index id from list_indices, e.g. sp500")],
        as_of: Annotated[
            IsoDate | None, Field(description="YYYY-MM-DD; the members on this day; default today")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """The members of one index on a day (default today) as instrument
        ids. An index not stored yet is refused: run fetch_index first.
        `count` is all of them: page a long list with limit and offset."""
        path = f"/api/market/indices/{seg(index_id)}/members"
        return page_of_list(await t.get(path, {"as_of": iso(as_of)}), "tickers", limit, offset)

    @server.tool(annotations=READ)
    async def get_bars(
        ticker: Ticker,
        interval: Annotated[str, Field(description="bar interval, e.g. 1d, 1h, 5m")] = "1d",
        start: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; first day to include; default the first stored"),
        ] = None,
        end: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; last day to include; default the latest stored"),
        ] = None,
        adjusted: Annotated[
            bool,
            Field(
                description="true (default): adjusted for splits and dividends. false: as traded that day"
            ),
        ] = True,
        limit: Annotated[int | None, Field(ge=1, description="max bars")] = None,
    ) -> dict[str, Any]:
        """OHLCV bars for one instrument at one interval."""
        return await t.get(
            "/api/market/bars",
            {
                "ticker": ticker,
                "interval": interval,
                "start": iso(start),
                "end": iso(end),
                "limit": limit,
                "adjusted": adjusted,
            },
        )

    @server.tool(annotations=READ)
    async def get_filed_accounts(
        ticker: Ticker,
        quarters: Annotated[int, Field(ge=1, le=40, description="most quarters")] = 2,
        years: Annotated[int, Field(ge=1, le=20, description="most years")] = 1,
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD: only what was filed by that day; default today"),
        ] = None,
    ) -> dict[str, Any]:
        """A US company's last twelve months, basic ratios, quarters and years
        from its own SEC filings. ``trailing_year`` is the last twelve months.
        Each figure names its ``filings``, and ``worked_out`` marks one Stonks
        worked out from other filed figures. Payments are negative. A line
        that is not there could not be read without a guess, so never fill it
        in yourself. ``missing`` and ``note`` say why there is nothing."""
        return await t.get(
            f"/api/market/instruments/{seg(ticker)}/filed-accounts",
            {"quarters": quarters, "years": years, "as_of": iso(as_of)},
        )

    @server.tool(annotations=READ)
    async def get_filing_text(
        ticker: Ticker,
        form: Annotated[
            str,
            Field(
                max_length=20,
                description="the newest filing of this form: 10-K (year), 10-Q (quarter), 8-K (news)",
            ),
        ] = "10-K",
        accession_number: Annotated[
            str | None, Field(description="this exact filing instead, e.g. 0000320193-25-000079")
        ] = None,
        section: Annotated[
            str | None,
            Field(
                max_length=40,
                description="item number: 1A risk factors, 7 management's discussion, "
                "2.02 earnings; for a 10-Q also the part, e.g. Part II, Item 1A",
            ),
        ] = None,
        find: Annotated[
            str | None, Field(max_length=100, description="only passages that hold these words")
        ] = None,
        offset: Annotated[int, Field(ge=0, description="next_offset of the last answer")] = 0,
        limit: Annotated[int, Field(ge=1, le=8, description="most passages")] = 4,
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD: only a filing made by that day; default today"),
        ] = None,
    ) -> dict[str, Any]:
        """What a US company wrote in its own SEC filing, as passages to
        quote. Quote ``text`` word for word, name the form, the filing date
        and the section, and give the ``link``. Without ``section`` it lists
        the ``sections`` of the filing. ``missing`` and ``note`` say why there
        is nothing. Press releases attached to an 8-K are not in it."""
        return await t.get(
            f"/api/market/instruments/{seg(ticker)}/filing-text",
            {
                "form": form,
                "accession_number": accession_number,
                "section": section,
                "find": find,
                "offset": offset,
                "limit": limit,
                "as_of": iso(as_of),
            },
        )

    @server.tool(annotations=READ)
    async def get_coverage(
        ticker: Annotated[
            str | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        interval: Annotated[
            str | None, Field(description="only this bar interval, e.g. 1d or 1h; default all")
        ] = None,
        search: Annotated[str | None, Field(description="part of a ticker, any case")] = None,
        freshness: Annotated[
            Literal["fresh", "stale", "old"] | None,
            Field(description="only series this fresh, by the sessions they miss"),
        ] = None,
        sort: Annotated[
            Literal["ticker", "interval", "first_bar", "last_bar", "rows"] | None,
            Field(description="sort the whole list by this"),
        ] = None,
        dir: Annotated[Literal["asc", "desc"], Field(description="asc or desc, with sort")] = "asc",
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Data coverage: first/last bar and bar count per instrument and interval."""
        return await t.get(
            "/api/market/coverage",
            {
                "ticker": ticker,
                "interval": interval,
                "q": search,
                "freshness": freshness,
                "sort": sort,
                "dir": dir,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def get_market_breadth(
        as_of: Annotated[
            IsoDate | None,
            Field(description="YYYY-MM-DD; breadth on this day; default the latest stored session"),
        ] = None,
    ) -> dict[str, Any]:
        """Market breadth from the lake, display only: advances and declines,
        the share of stocks above their 50 and 200 day averages, new one year
        highs and lows, and distribution days on the index (falls of 0.2% or
        more on higher volume), each with a plain sentence."""
        return await t.get("/api/market/breadth", {"as_of": iso(as_of)})

    @server.tool(annotations=READ)
    async def list_orders(
        portfolio_id: PortfolioId = None,
        tick_id: Annotated[
            str | None, Field(description="only orders of this trading run (list_ticks)")
        ] = None,
        strategy_id: Annotated[
            str | None, Field(description="only orders of this strategy")
        ] = None,
        ticker: Annotated[
            str | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        status: Annotated[
            str | None,
            Field(description="pending, filled, partially_filled, rejected or cancelled"),
        ] = None,
        origin: Annotated[
            Literal["strategy", "manual"] | None,
            Field(description="who placed them; default all"),
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Orders placed by trading runs, newest first, with optional filters."""
        return await t.get(
            "/api/orders",
            {
                "portfolio_id": portfolio_id,
                "tick_id": tick_id,
                "strategy_id": strategy_id,
                "ticker": ticker,
                "status": status,
                "origin": origin,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def list_fills(
        portfolio_id: PortfolioId = None,
        tick_id: Annotated[
            str | None, Field(description="only fills of this trading run (list_ticks)")
        ] = None,
        ticker: Annotated[
            str | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        order_client_id: Annotated[
            str | None, Field(description="only the fills of this order (its client_id)")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Fills (executions) of orders, with optional filters."""
        return await t.get(
            "/api/orders/fills",
            {
                "portfolio_id": portfolio_id,
                "tick_id": tick_id,
                "ticker": ticker,
                "order_client_id": order_client_id,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def list_ticks(
        status: Annotated[str | None, Field(description="running, ok, partial or error")] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Trading runs, newest first. Summaries show the global
        outcome and the parts about your own portfolios only."""
        return await t.get("/api/ticks", {"status": status, "limit": limit, "offset": offset})

    @server.tool(annotations=READ)
    async def get_tick(
        tick_id: Annotated[str, Field(description="a trading run id from list_ticks")],
        portfolio_id: PortfolioId = None,
    ) -> dict[str, Any]:
        """One trading run with the orders it placed in your
        portfolios (or in ``portfolio_id`` only)."""
        return await t.get(f"/api/ticks/{seg(tick_id)}", {"portfolio_id": portfolio_id})

    @server.tool(annotations=READ)
    async def list_ingest_runs(
        kind: Annotated[
            str | None, Field(description="only this kind of update, e.g. prices or fundamentals")
        ] = None,
        status: Annotated[
            str | None, Field(description="running, ok, partial, error or cancelled")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Market-data updates (source, kind, tickers ok/failed, status)."""
        return await t.get(
            "/api/ingest/runs", {"kind": kind, "status": status, "limit": limit, "offset": offset}
        )

    @server.tool(annotations=READ)
    async def list_quarantined_bars(
        ticker: Annotated[
            Ticker | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        start: Annotated[str | None, Field(description="bars of this day or later")] = None,
        end: Annotated[str | None, Field(description="bars of this day or earlier")] = None,
        reason: Annotated[
            QuarantineReason | None, Field(description="only bars set aside for this reason")
        ] = None,
        include_released: Annotated[
            bool, Field(description="also list bars an admin put back")
        ] = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Price bars the data checks set aside, so no chart, test or trade uses
        them: when, why and the values. Reading only: an admin releases one in
        the shell or the API."""
        return await t.get(
            "/api/data/quarantine",
            {
                "ticker": ticker,
                "start": start,
                "end": end,
                "reason": reason,
                "include_released": include_released,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def list_statement_flags(
        ticker: Annotated[
            Ticker | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        severity: Annotated[
            Literal["error", "warning"] | None, Field(description="only this severity")
        ] = None,
        include_reviewed: Annotated[
            bool, Field(description="also the ones an admin marked as reviewed")
        ] = False,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Statement periods the accounting audit flagged (BL-36): balance
        identity, net income and cash mismatches, quarters vs annual, filings
        dated before period end, negative shares. Error flags make lab
        preflight warn."""
        return await t.get(
            "/api/statements/flags",
            {
                "ticker": ticker,
                "severity": severity,
                "include_reviewed": include_reviewed,
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def get_catalog() -> dict[str, Any]:
        """Strategy classes that can be backtested or tuned, with their parameter
        specs, plus the valid bar intervals and asset classes."""
        return {
            "strategies": await t.get("/api/catalog/strategies"),
            "intervals": await t.get("/api/catalog/intervals"),
            "asset_classes": await t.get("/api/catalog/asset-classes"),
        }

    @server.tool(annotations=READ)
    async def list_jobs(
        status: Annotated[JobStatus | None, Field(description="only jobs in this state")] = None,
        kind: Annotated[
            str | None,
            Field(
                description="`backtest`, `lab_run`, `ingest`, `tick`, `studio_backtest`, "
                "`studio_lab_run`"
            ),
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Background jobs (backtests, lab runs, data updates, trading runs), newest first,
        without their results. `get_job` has the result of one."""
        return await t.get(
            "/api/jobs", {"status": status, "kind": kind, "limit": limit, "offset": offset}
        )

    @server.tool(annotations=READ)
    async def get_job(job_id: JobId) -> dict[str, Any]:
        """One background job: status, progress, and its result once finished.
        A curve in the result is given as its first point, last point and count."""
        return without_curves(await t.get(f"/api/jobs/{seg(job_id)}"))

    @server.tool(annotations=READ)
    async def get_pnl(
        since: Since = None,
        portfolio_id: PortfolioId = None,
        view: Annotated[
            Literal["full", "overview"],
            Field(description="overview: the same figures with the last three months of rows only"),
        ] = "full",
    ) -> dict[str, Any]:
        """Daily P&L of one of your portfolios (last snapshot per UTC day). Returns
        and drawdown are measured from inception even when since trims the rows.
        ``returns`` holds the TWR and MWR, each with the dates it covers and
        "annualized" when it is per year. The rows' changes are plain changes
        in value, deposits and withdrawals in them."""
        return await t.get(
            "/api/pnl", {"since": iso(since), "portfolio_id": portfolio_id, "view": view}
        )

    @server.tool(annotations=READ)
    async def list_shadow_decisions(
        strategy_id: Annotated[str | None, Field(description="only this strategy on trial")] = None,
        ticker: Annotated[
            str | None, Field(description="only this instrument, e.g. AAPL.US")
        ] = None,
        as_of: Annotated[
            IsoDate | None, Field(description="YYYY-MM-DD; only the decisions of this day")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """Orders of the test books of strategies on trial (never sent to a broker), newest first."""
        return await t.get(
            "/api/shadow/decisions",
            {
                "strategy_id": strategy_id,
                "ticker": ticker,
                "as_of": iso(as_of),
                "limit": limit,
                "offset": offset,
            },
        )

    @server.tool(annotations=READ)
    async def list_shadow_pnl(
        since: Since = None, limit: Limit = 50, offset: Offset = 0
    ) -> dict[str, Any]:
        """Latest value, return and worst drawdown of the test book of every
        strategy on trial: paper results. ``figures`` gives the period to
        quote; when ``too_early`` is true quote only the days."""
        return await t.get(
            "/api/shadow/pnl", {"since": iso(since), "limit": limit, "offset": offset}
        )

    @server.tool(annotations=READ)
    async def get_shadow_pnl(strategy_id: StrategyId, since: Since = None) -> dict[str, Any]:
        """Daily P&L of the test book of one strategy on trial."""
        return await t.get(f"/api/shadow/strategies/{seg(strategy_id)}/pnl", {"since": iso(since)})

    @server.tool(annotations=READ)
    async def get_golive_report(
        strategy_id: StrategyId,
        since: Annotated[
            IsoDate | None, Field(description="first day of the paper period, default all")
        ] = None,
    ) -> dict[str, Any]:
        """The approval check for one strategy: every check of its paper period
        (days, trades, drawdown, Sharpe against the backtest, MinTRL, ...)
        with its value, limit and pass or fail, and the verdict. Read it
        before promote_strategy: an override skips exactly these checks."""
        return await t.get(f"/api/strategies/{seg(strategy_id)}/golive", {"since": iso(since)})

    @server.tool(annotations=READ)
    async def list_ledger_runs(
        strategy_class: Annotated[
            str | None, Field(max_length=200, description="only runs of this module:Class")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """The trial ledger: every recorded lab run, newest first, with its
        hypothesis, tuner, budget, trials run and failed, best score and
        verdict. Trials of a class add up across runs, which is what the
        deflated Sharpe and other multiple-testing checks count."""
        return await t.get(
            "/api/lab/ledger",
            {"strategy_class": strategy_class, "limit": limit, "offset": offset},
        )

    @server.tool(annotations=READ)
    async def get_ledger_run(
        run_id: Annotated[str, Field(description="a lab run id from list_ledger_runs")],
    ) -> dict[str, Any]:
        """One recorded lab run with every trial (parameters, score, status)
        and the trial count of its strategy class across all runs, plus the
        test results and benchmark figures of a finished run. Read two runs to
        compare them, and always give a Sharpe ratio with its trial count."""
        return without_curves(await t.get(f"/api/lab/ledger/{seg(run_id)}"))

    @server.tool(annotations=READ)
    async def get_schedule(
        limit: Annotated[int, Field(ge=1, le=200, description="recent runs to show")] = 20,
    ) -> dict[str, Any]:
        """The scheduler: each job with its next run and last outcome, the
        most recent runs (did last night's trading run go?), and the market
        session today and next (open, close, and whether it is open now)."""
        return await t.get("/api/schedule", {"limit": limit})

    @server.tool(annotations=READ)
    async def list_alerts(
        level: Annotated[
            Literal["info", "warning", "error"] | None,
            Field(description="only alerts of this level"),
        ] = None,
        category: Annotated[
            list[AlertCategory] | None, Field(description="only these kinds; default all")
        ] = None,
        limit: Limit = 50,
        offset: Offset = 0,
    ) -> dict[str, Any]:
        """System alerts for you, newest first (admins also see operational
        alerts with no single recipient): failed runs, halts, stale data."""
        return await t.get(
            "/api/alerts", {"level": level, "category": category, "limit": limit, "offset": offset}
        )

    @server.tool(annotations=READ)
    async def get_health_report(
        tickers: Annotated[
            list[str] | None,
            Field(description="bar-freshness tickers; default [production].universe"),
        ] = None,
    ) -> dict[str, Any]:
        """Operational health (every `stonks health` check): bar freshness, stuck
        trading runs and data updates, recent data update failures; see `healthy`."""
        return await t.get("/api/health/report", {"tickers": tickers})

    @server.tool(annotations=READ)
    async def get_price_check() -> dict[str, Any]:
        """The newest second-source price check: each held and signalled
        ticker's vendor close and adjusted return against a second source,
        and the tickers whose opening orders the trading run holds (`held`),
        all under `result`, which is null before the first check."""
        return {"result": await t.get("/api/health/price-check")}

    @server.tool(annotations=READ)
    async def get_stream_status() -> dict[str, Any]:
        """The intraday engine: running or not, its market, the dead-man
        (`silent` after no bar close for `deadman_minutes` in market hours), the
        stream (connected, last event age, bars built, late prices), dispatch lag
        and event to order latency. `engine_state` is `off`, `not_started`,
        `starting`, `live`, `stale`, `crashed` or `closed`, and `engine_note`
        and `streaming_note` say in one sentence what that means. `engines` is
        empty until an engine runs."""
        return await t.get("/api/stream/status")
