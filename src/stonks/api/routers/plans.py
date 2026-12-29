"""Your regular investing plans (Gap 2 of docs/requirements/lead.md): a set
amount into one of your portfolios on a schedule, on a simulated portfolio
or as reminders. Another person's plan is a 404, admins included."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path
from pydantic import BaseModel, ConfigDict

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.plans import (
    PlanBuyLineView,
    PlanCreate,
    PlanDateView,
    PlanLineMark,
    PlanRunView,
    PlanView,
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
    portfolio follows). It runs on a simulated portfolio or as reminders."""
    return services.plans.create(principal, body)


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
    """New terms from the next due date. The old version is kept."""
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
    record, never a Stonks fill."""
    return services.plans.mark(principal, plan_id, due_date, ticker, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
