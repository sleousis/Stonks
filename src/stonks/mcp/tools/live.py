"""Live trading reads (roadmap 19.9, 19.13): a live portfolio's stage, its
gate report, the allocation, the live rules, buying power and margin use,
and the IB Gateway health.

Read only. Promoting a stage and changing the allocation or the account
profile need a fresh second factor, so they stay in the console (and the
operator's shell). The dry-run preview runs a tick through the broker, so
it stays in the console and the CLI too."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any

from pydantic import Field

from stonks.mcp.tools.common import READ, ToolContext, seg

LivePortfolio = Annotated[str, Field(description="a portfolio id of yours (pf_...)")]


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def get_live_stage(
        portfolio_id: LivePortfolio,
        days: Annotated[int, Field(description="how many of the latest sessions to report")] = 30,
    ) -> dict[str, Any]:
        """A portfolio's live stage (sim_paper, gateway_readonly, broker_paper, live_small,
        live_scale, with exchange_practice in place of broker_paper at an
        exchange with no test account), its stage changes, and the last sessions' gate metrics:
        orders sent, rejected and stuck, fills with no commission, the TCA
        gap, the book's and the test book's returns, and drift."""
        return await t.get(
            f"/api/portfolios/{seg(portfolio_id)}/live/stage",
            {"days": max(1, min(int(days), 260))},
        )

    @server.tool(annotations=READ)
    async def get_live_gate_report(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """What the move to the next stage needs, checked now. A check
        with passed = null has no data yet and does not block. Moving up is
        done in the web app with a fresh second factor, never here."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/gate-report")

    @server.tool(annotations=READ)
    async def get_live_path(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """Every gate left between paper and real money for a portfolio, in order
        (paper days, a recent replay, the approval check, the broker, the
        owner's account checks, each stage gate, broker paper sessions, the
        Stop trading drill, the allocation), each with its state and the one
        action that clears it. Checked now, read only."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/path")

    @server.tool(annotations=READ)
    async def get_live_record(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """A portfolio's real-money record since its first day at live_small:
        per session its own return, its test book's and a replayed test's
        (a missing one with its reason), the test's range, the gap in one
        sentence, one phrase (On track, Below what its test suggested, Too
        early to tell), whether it is proof yet, the expectation frozen at
        the move to real money, and every change, deposit, manual order and
        halt with its date and reason."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/record")

    @server.tool(annotations=READ)
    async def get_live_allocation(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """How much Stonks may trade in a live portfolio, set by hand by its
        owner (amount null: not set, so nothing opens)."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/allocation")

    @server.tool(annotations=READ)
    async def get_live_rules(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """Which live safeguards and account rules act on a live portfolio,
        with their settings as its book follows them."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/rules")

    @server.tool(annotations=READ)
    async def get_live_margin(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """Buying power and margin use of a live portfolio, read from the
        broker now: equity, available funds, initial and maintenance margin,
        the margin cushion and its level (ok, warn, reduce, call), the
        safety buffer, and whether the pattern day trader rule binds. A
        margin account is chosen in the web app with a fresh second factor,
        never here."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/margin")

    @server.tool(annotations=READ)
    async def get_live_capabilities(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """What a live portfolio needs from its broker (account balances,
        what-if margin, quotes, borrow, executions) and whether the broker
        has each, checked now. One it lacks reads "not available at this
        broker", with what happens to opening orders."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/capabilities")

    @server.tool(annotations=READ)
    async def get_options_live(portfolio_id: LivePortfolio) -> dict[str, Any]:
        """Whether an option order may open in a live portfolio (off until
        its trader sets a level), with every reason it may not: the admin's
        off switch, the live stage and the options approval level (none,
        covered, spreads, naked). Setting the level needs a fresh second
        factor in the web app."""
        return await t.get(f"/api/portfolios/{seg(portfolio_id)}/live/options")

    @server.tool(annotations=READ)
    async def get_broker_gateways() -> dict[str, Any]:
        """Broker health: which of your portfolios reach their broker, since
        when one does not, and the auto books of yours the outage paused.
        Admins also get each IB Gateway (login, account, last good check,
        next weekly login)."""
        return await t.get("/api/brokers/gateways")
