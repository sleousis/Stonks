"""Your regular investing plans (Gap 2 of docs/requirements/lead.md): a set
amount into one of your portfolios on a schedule. A plan reminds you, asks
you first or acts by itself, on paper or at your broker. Another person's
plan is a 404, admins included."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Response
from pydantic import BaseModel, ConfigDict, Field

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.plan_views import (
    PlanAnswer,
    PlanBuyLineView,
    PlanCreate,
    PlanDateView,
    PlanDraftCreate,
    PlanDraftView,
    PlanLineMark,
    PlanMoneyChoice,
    PlanPreviewAsk,
    PlanPreviewView,
    PlanRebalanceView,
    PlanReplayView,
    PlanRunView,
    PlanView,
    PlanWholeFundAnswer,
)
from stonks.auth import Permission
from stonks.plans.terms import PlanTerms

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/plans",
    tags=["plans"],
    responses=PROBLEM_RESPONSES,
)

PlanId = Annotated[str, Path(max_length=64)]
Ticker = Annotated[str, Path(max_length=40)]


class PlanActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["pause", "resume", "skip", "end"]


class PlanReplayAsk(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date | None = Field(default=None, description="5 years before the end by default.")
    end: date | None = Field(default=None, description="Today by default.")
    benchmark: str | None = Field(default=None, max_length=40)


class PlanRunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    as_of: date | None = None


@router.get("", response_model=Page[PlanView], operation_id="listPlans")
def list_plans(services: ServicesDep, principal: PrincipalDep, page: PageDep) -> Page[PlanView]:
    """Your plans, ended ones last, each with its next date."""
    return page_of(services.plans.list(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=PlanView,
    operation_id="createPlan",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def create_plan(body: PlanCreate, services: ServicesDep, principal: PrincipalDep) -> PlanView:
    """A new plan: an amount, a currency, a cadence, a first date, one of your
    portfolios and a target (a fixed mix with weights, or a strategy the
    portfolio follows). It starts as reminders or on paper."""
    return services.plans.create(principal, body)


@router.post(
    "/preview",
    response_model=PlanPreviewView,
    operation_id="previewPlan",
    dependencies=needs(Permission.READ),
)
def preview_plan(
    body: PlanPreviewAsk, services: ServicesDep, principal: PrincipalDep
) -> PlanPreviewView:
    """What these terms would do, before you save them: the first list and its
    cost, about how long to save for a share that costs more than the amount,
    the limits that would cut a buy, and whether you may buy each ticker.
    Nothing is saved. `plan_id`: they would change this plan."""
    return services.plans.preview(principal, body)


@router.post(
    "/run",
    response_model=PlanRunView,
    operation_id="runPlans",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_plans(
    services: ServicesDep, principal: PrincipalDep, body: PlanRunRequest | None = None
) -> PlanRunView:
    """Work every due plan date of every person now (the scheduler runs this
    after the closes are in, before the trading run)."""
    return services.plans.run_view(principal, body.as_of if body else None)


@router.get("/{plan_id}", response_model=PlanView, operation_id="getPlan")
def get_plan(plan_id: PlanId, services: ServicesDep, principal: PrincipalDep) -> PlanView:
    """One plan with what its next date will buy at today's prices."""
    return services.plans.get(principal, plan_id)


@router.put(
    "/{plan_id}",
    response_model=PlanView,
    operation_id="changePlan",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def change_plan(
    plan_id: PlanId, body: PlanTerms, services: ServicesDep, principal: PrincipalDep
) -> PlanView:
    """New terms from the next due date. The old version is kept. A plan
    that trades real money asks for a fresh second factor when more money is
    at stake. A plan about real money (its own orders, or a list you buy by
    hand) takes no change from an API token (409 `plan_draft_only`: send a
    draft instead)."""
    return services.plans.change(principal, plan_id, body)


@router.post(
    "/{plan_id}/actions",
    response_model=PlanView,
    operation_id="actOnPlan",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def act_on_plan(
    plan_id: PlanId, body: PlanActionRequest, services: ServicesDep, principal: PrincipalDep
) -> PlanView:
    """pause, resume, skip (the next date only) or end."""
    return services.plans.act(principal, plan_id, body.action)


@router.get("/{plan_id}/dates", response_model=Page[PlanDateView], operation_id="listPlanDates")
def list_plan_dates(
    plan_id: PlanId, services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[PlanDateView]:
    """Every date of the plan, newest first: what happened and why, with its list."""
    return page_of(services.plans.dates(principal, plan_id), page)


@router.get("/{plan_id}/rebalance", response_model=PlanRebalanceView, operation_id="rebalancePlan")
def rebalance_plan(
    plan_id: PlanId, services: ServicesDep, principal: PrincipalDep
) -> PlanRebalanceView:
    """The trades of a full rebalance of what the plan holds, with their cost
    and tax. Nothing is ordered: a plan never sells by itself."""
    return services.plans.rebalance(principal, plan_id)


@router.get("/{plan_id}/replay", response_model=PlanReplayView, operation_id="replayPlan")
def replay_plan(
    plan_id: PlanId,
    services: ServicesDep,
    principal: PrincipalDep,
    start: date | None = None,
    end: date | None = None,
    benchmark: Annotated[str | None, Query(max_length=40)] = None,
) -> PlanReplayView:
    """The plan's own terms over past prices (5 years by default), beside the
    same deposits kept in cash and put into `benchmark`."""
    return services.plans.replay(principal, plan_id, start=start, end=end, benchmark=benchmark)


@router.post(
    "/{plan_id}/replay",
    **JOB_CREATED,
    operation_id="replayStrategyPlan",
    dependencies=needs(Permission.LAB_RUN),
)
def replay_strategy_plan(
    plan_id: PlanId,
    body: PlanReplayAsk,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Replay a plan on a followed strategy: a backtest of the strategy that
    gets the plan's amount on each due date. It is a test like any other: it
    stops at the strategy's practice end and seeing it counts as a look.
    `money` of `GET /api/lab/backtests/{job_id}/result` says what became of
    the money."""
    request = services.plans.strategy_replay(
        principal, plan_id, start=body.start, end=body.end, benchmark=body.benchmark
    )
    return accepted(services.lab.submit_backtest(request, owner_id=principal.user_id), response)


@router.post(
    "/{plan_id}/drafts",
    status_code=201,
    response_model=PlanDraftView,
    operation_id="draftPlanChange",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def draft_plan_change(
    plan_id: PlanId, body: PlanDraftCreate, services: ServicesDep, principal: PrincipalDep
) -> PlanDraftView:
    """Propose a change to a plan. It does nothing until you apply it. The
    only way an API token, MCP or the assistant changes a real-money plan."""
    return services.plans.draft(principal, plan_id, body)


@router.post(
    "/{plan_id}/drafts/{draft_id}/apply",
    response_model=PlanView,
    operation_id="applyPlanDraft",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def apply_plan_draft(
    plan_id: PlanId, draft_id: PlanId, services: ServicesDep, principal: PrincipalDep
) -> PlanView:
    """Make a proposed change now, with every check of one you typed."""
    return services.plans.apply_draft(principal, plan_id, draft_id)


@router.post(
    "/{plan_id}/drafts/{draft_id}/discard",
    response_model=PlanView,
    operation_id="discardPlanDraft",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def discard_plan_draft(
    plan_id: PlanId, draft_id: PlanId, services: ServicesDep, principal: PrincipalDep
) -> PlanView:
    """Drop a proposed change."""
    return services.plans.discard_draft(principal, plan_id, draft_id)


@router.post(
    "/{plan_id}/dates/{due_date}/answer",
    response_model=PlanDateView,
    operation_id="answerPlanDate",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def answer_plan_date(
    plan_id: PlanId,
    due_date: date,
    body: PlanAnswer,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PlanDateView:
    """Say yes or no to a list that asked first. Yes puts the amount in and
    buys the list on paper, no closes the date. At a broker you answer by
    approving the order tickets."""
    return services.plans.answer(principal, plan_id, due_date, yes=body.yes)


@router.post(
    "/{plan_id}/dates/{due_date}/catch-up",
    response_model=PlanDateView,
    operation_id="catchUpPlanDate",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def catch_up_plan_date(
    plan_id: PlanId, due_date: date, services: ServicesDep, principal: PrincipalDep
) -> PlanDateView:
    """Buy a missed date after all. Works once."""
    return services.plans.catch_up(principal, plan_id, due_date)


@router.post(
    "/{plan_id}/dates/{due_date}/money",
    response_model=PlanDateView,
    operation_id="choosePlanMoney",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def choose_plan_money(
    plan_id: PlanId,
    due_date: date,
    body: PlanMoneyChoice,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PlanDateView:
    """Answer for a date that was missed because its money never reached your
    broker: skip it (also what no answer does), invest what arrived, or wait
    5 more trading days. Never more than the plan's amount."""
    return services.plans.choose_money(principal, plan_id, due_date, body.choice)


@router.post(
    "/{plan_id}/whole-fund",
    response_model=PlanView,
    operation_id="setPlanWholeFund",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def set_plan_whole_fund(
    plan_id: PlanId, body: PlanWholeFundAnswer, services: ServicesDep, principal: PrincipalDep
) -> PlanView:
    """Say once that one broad fund may be the whole of this plan, or take it
    back. Only for a mix of one fund whose holdings Stonks can see and that
    has no part above your limit for one name. Only this plan's own buys pass
    that limit. Not from an API token, and a fresh second factor when the
    plan trades real money."""
    return services.plans.set_whole_fund(principal, plan_id, body.ticker, yes=body.yes)


@router.post(
    "/{plan_id}/dates/{due_date}/lines/{ticker}",
    response_model=PlanBuyLineView,
    operation_id="markPlanLine",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def mark_plan_line(
    plan_id: PlanId,
    due_date: date,
    ticker: Ticker,
    body: PlanLineMark,
    services: ServicesDep,
    principal: PrincipalDep,
) -> PlanBuyLineView:
    """Mark a line of a list done (bought as listed at the price you type),
    changed (another number of shares) or skipped. What you type is your own
    record, never a Stonks fill. After a split, numbers that look like old
    shares are asked about first (409 `plan_split_question`): send them again
    with `counted`."""
    return services.plans.mark(principal, plan_id, due_date, ticker, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
