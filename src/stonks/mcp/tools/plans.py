"""Regular investing plan tools (Gap 2 of docs/requirements/lead.md): list,
read, try, create, change, pause, resume, skip, end and replay your plans.
Writes need ``confirm=true``. A plan about real money only takes a
draft from here: nothing changes until you apply it in the web app
(REQ-LEAD-EASE-3)."""

# No ``from __future__ import annotations`` (see common.py).

from typing import Annotated, Any, Literal

from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import Field

from stonks.mcp.client import ApiError
from stonks.mcp.guards import applied, preview
from stonks.mcp.tools.common import JOB, READ, Confirm, ToolContext, drop_none, items, seg

#: Changes what a plan does with your money, on paper or as reminders.
PLAN_WRITE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)

PlanId = Annotated[str, Field(description="a plan id from list_plans")]
Amount = Annotated[float, Field(gt=0, description="the money of each due date")]
Cadence = Literal["weekly", "monthly", "quarterly"]
CADENCE = "how often the plan buys"
Name = Annotated[str | None, Field(max_length=80, description="your name for the plan")]
Mix = Annotated[
    dict[str, float] | None,
    Field(description="ticker to its share, 0.6 is 60%, adding up to 1"),
]
Acts = Literal["remind", "ask", "auto"]
ACTS = (
    "remind: a list on the due date, you buy yourself; ask: waits for your yes, on paper;"
    " auto: does it by itself, on paper"
)
Band = Annotated[
    float | None,
    Field(gt=0, le=1, description="drift before a rebalance is suggested (0.05 is 5 points)"),
]
DRAFTED = (
    "This plan is about real money, so nothing changed. The change waits on the plan's page in"
    " the web app, where you apply or discard it."
)


def _target(mix: dict[str, float] | None, strategy_id: str | None) -> dict[str, Any] | None:
    if mix and strategy_id:
        raise ToolError("give a mix or a strategy_id, not both")
    if mix:
        return {"kind": "mix", "weights": mix}
    return {"kind": "strategy", "strategy_id": strategy_id} if strategy_id else None


async def _or_draft(
    t: ToolContext, plan_id: str, direct: Any, draft: dict[str, Any]
) -> dict[str, Any]:
    """The change itself, or a draft of it when the plan is about real money."""
    try:
        return applied(plan=await direct)
    except ApiError as exc:
        if exc.code != "plan_draft_only":
            raise ToolError(t.api.redact(str(exc))) from None
    made = await t.post(f"/api/plans/{plan_id}/drafts", draft)
    return {"preview": False, "applied": False, "draft": made, "next_step": DRAFTED}


def register(t: ToolContext) -> None:
    server = t.server

    @server.tool(annotations=READ)
    async def list_plans() -> dict[str, Any]:
        """Your regular investing plans: amount, schedule, mix or strategy,
        how each acts and whether it uses paper or real money."""
        return items(await t.get("/api/plans"))

    @server.tool(annotations=READ)
    async def get_plan(plan_id: PlanId) -> dict[str, Any]:
        """One plan: its terms, what the next date would buy and why, the
        tickers it stopped buying, its drift and its open drafts."""
        return await t.get(f"/api/plans/{seg(plan_id)}")

    @server.tool(annotations=READ)
    async def list_plan_dates(plan_id: PlanId) -> dict[str, Any]:
        """Every past due date of a plan, newest first: bought, carried,
        skipped or missed, with the reason and each line."""
        return items(await t.get(f"/api/plans/{seg(plan_id)}/dates"))

    @server.tool(annotations=READ)
    async def replay_plan(
        plan_id: PlanId,
        start: Annotated[str | None, Field(description="YYYY-MM-DD, default 5 years ago")] = None,
        end: Annotated[str | None, Field(description="YYYY-MM-DD, default today")] = None,
        benchmark: Annotated[str | None, Field(description="one ticker to compare with")] = None,
    ) -> dict[str, Any]:
        """The plan's own terms over past prices, beside the same deposits
        kept in cash and put into a benchmark. The past does not say what
        comes next."""
        query = drop_none({"start": start, "end": end, "benchmark": benchmark})
        return await t.get(f"/api/plans/{seg(plan_id)}/replay", query)

    @server.tool(annotations=JOB)
    async def replay_strategy_plan(
        plan_id: PlanId,
        start: Annotated[str | None, Field(description="YYYY-MM-DD, default 5 years ago")] = None,
        end: Annotated[str | None, Field(description="YYYY-MM-DD, default today")] = None,
        benchmark: Annotated[str | None, Field(description="one ticker to compare with")] = None,
    ) -> dict[str, Any]:
        """Queue the replay of a plan on a followed strategy: a backtest of
        the strategy that gets the plan's amount on each due date. It counts
        as a test of the strategy. Use wait_for_job, then read `money`. A
        plan on a fixed mix uses replay_plan."""
        body = drop_none({"start": start, "end": end, "benchmark": benchmark})
        return await t.post(f"/api/plans/{seg(plan_id)}/replay", body)

    @server.tool(annotations=READ)
    async def get_plan_rebalance(plan_id: PlanId) -> dict[str, Any]:
        """The trades of a full rebalance of what a plan holds, with their
        cost and tax. Nothing is ordered: a plan never sells by itself."""
        return await t.get(f"/api/plans/{seg(plan_id)}/rebalance")

    @server.tool(annotations=PLAN_WRITE)
    async def create_plan(
        portfolio_id: Annotated[str, Field(description="one of your portfolios")],
        amount: Amount,
        currency: Annotated[str, Field(description="like EUR")],
        cadence: Annotated[Cadence, Field(description=CADENCE)],
        first_date: Annotated[str, Field(description="YYYY-MM-DD, later dates keep its day")],
        mix: Mix = None,
        strategy_id: Annotated[
            str | None, Field(description="or a strategy the portfolio follows")
        ] = None,
        acts: Annotated[Acts, Field(description=ACTS)] = "remind",
        name: Name = None,
        drift_band: Band = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Create a regular investing plan. It starts as reminders or on
        paper, never with real orders. Without confirm=true returns what the
        first date would buy, how long to save for an expensive share, and
        any problem, and saves nothing."""
        target = _target(mix, strategy_id)
        if target is None:
            raise ToolError("give a mix or a strategy_id")
        body = drop_none(
            {
                "portfolio_id": portfolio_id,
                "amount": amount,
                "currency": currency.upper(),
                "cadence": cadence,
                "first_date": first_date,
                "target": target,
                "acts": acts,
                "name": name,
                "drift_band": drift_band,
            }
        )
        if not confirm:
            found = await t.post("/api/plans/preview", body)
            return preview(request=body, result=found, warnings=found.get("problems") or [])
        return applied(plan=await t.post("/api/plans", body))

    @server.tool(annotations=PLAN_WRITE)
    async def change_plan(
        plan_id: PlanId,
        amount: Annotated[
            float | None, Field(gt=0, description="the new money of each due date")
        ] = None,
        cadence: Annotated[Cadence | None, Field(description=CADENCE)] = None,
        first_date: Annotated[str | None, Field(description="YYYY-MM-DD")] = None,
        mix: Mix = None,
        acts: Annotated[Acts | None, Field(description=ACTS)] = None,
        name: Name = None,
        drift_band: Band = None,
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Change a plan from its next date. What you leave out stays. A plan
        about real money (its own orders, or a list you buy by hand) gets a
        draft instead, which you apply in the web app. Without confirm=true
        returns what the new terms would do."""
        pid = seg(plan_id)
        given = drop_none(
            {
                "amount": amount,
                "cadence": cadence,
                "first_date": first_date,
                "target": _target(mix, None),
                "acts": acts,
                "name": name,
                "drift_band": drift_band,
            }
        )
        if not given:
            raise ToolError("say what should change")
        plan = await t.get(f"/api/plans/{pid}")
        terms = {**plan["terms"], **given}
        if terms["acts"] == "remind":
            terms["book"] = "paper"  # a reminder sends no orders
        if not confirm:
            body = {**terms, "portfolio_id": plan["portfolio_id"], "plan_id": pid}
            found = await t.post("/api/plans/preview", body)
            return preview(
                before=plan["terms"],
                after=terms,
                result=found,
                warnings=found.get("problems") or [],
            )
        return await _or_draft(
            t, pid, t.api.put(f"/api/plans/{pid}", terms), {"action": "change", "terms": terms}
        )

    @server.tool(annotations=PLAN_WRITE)
    async def set_plan_state(
        plan_id: PlanId,
        action: Annotated[
            Literal["pause", "resume", "skip", "end"],
            Field(description="skip leaves out only the next date; end is for good"),
        ],
        confirm: Confirm = False,
    ) -> dict[str, Any]:
        """Pause, resume or end a plan, or skip its next date. A plan about
        real money gets a draft instead, which you apply in the web app. Without confirm=true returns the plan and changes nothing."""
        pid = seg(plan_id)
        if not confirm:
            plan = await t.get(f"/api/plans/{pid}")
            return preview(plan=plan, request={"action": action})
        return await _or_draft(
            t, pid, t.api.post(f"/api/plans/{pid}/actions", {"action": action}), {"action": action}
        )
