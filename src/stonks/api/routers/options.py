"""Options research routes (roadmap 17.6): stored chains with Greeks, the
options strategies and structures, a structure's payoff, options backtest
jobs, and the strategies that run each day on paper. Nothing here opens a
real position: that starts under ``/api/portfolios/{id}/live/options``
(``routers/live.py``) with a fresh second factor."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import (
    OptionalPrincipalDep,
    PageDep,
    PortfolioIdDep,
    PrincipalDep,
    ServicesDep,
    needs,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.option_strategies import (
    OptionRunView,
    OptionStrategiesDayRequest,
    OptionStrategiesDayView,
    StartPaperRun,
    StopRun,
)
from stonks.app.options import (
    OPTIONS_BACKTEST_JOB,
    CoveredCallsView,
    OptionChainView,
    OptionPayoffRequest,
    OptionPayoffView,
    OptionsBacktestRequest,
    OptionsBacktestView,
    OptionStrategyView,
    OptionStructureView,
    OptionUnderlyingView,
    OptionVolatilityView,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/options",
    tags=["options"],
    responses=PROBLEM_RESPONSES,
)

_Underlying = Annotated[str, Path(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._\-]+$")]


@router.get(
    "/underlyings",
    response_model=Page[OptionUnderlyingView],
    operation_id="listOptionUnderlyings",
    dependencies=needs(Permission.READ),
)
def list_underlyings(services: ServicesDep, page: PageDep) -> Page[OptionUnderlyingView]:
    """Underlyings with stored option chains, and the days they cover."""
    return page_of(services.options.underlyings(), page)


@router.get(
    "/chains/{underlying}",
    response_model=OptionChainView,
    operation_id="getOptionChain",
    dependencies=needs(Permission.READ),
)
def get_chain(
    underlying: _Underlying,
    services: ServicesDep,
    as_of: date | None = None,
    expiry: date | None = None,
) -> OptionChainView:
    """One expiry of a stored chain with our implied vol and Greeks, calls
    and puts side by side by strike. ``as_of`` picks the last stored day on
    or before it (the latest without it). ``expiry`` defaults to the one
    nearest 30 days out."""
    return services.options.chain(underlying, as_of=as_of, expiry=expiry)


@router.get(
    "/volatility/{underlying}",
    response_model=OptionVolatilityView,
    operation_id="getOptionVolatility",
    dependencies=needs(Permission.READ),
)
def get_volatility(
    underlying: _Underlying,
    services: ServicesDep,
    as_of: date | None = None,
    expiry: date | None = None,
    lookback_days: Annotated[int, Query(ge=30, le=1095)] = 365,
) -> OptionVolatilityView:
    """The at-the-money implied vol of each expiry, the move to each expiry
    the straddle prices in, the skew of one expiry, and the IV rank and IV
    percentile of the chain's day over ``lookback_days`` calendar days of
    stored at-the-money vol history, from a stored chain. ``as_of`` picks
    the last stored day on or before it; ``expiry`` picks the skew's expiry
    (nearest 30 days out by default)."""
    return services.options.volatility(
        underlying, as_of=as_of, expiry=expiry, lookback_days=lookback_days
    )


@router.get(
    "/strategies",
    response_model=list[OptionStrategyView],
    operation_id="listOptionStrategies",
    dependencies=needs(Permission.READ),
)
def list_strategies(services: ServicesDep) -> list[OptionStrategyView]:
    """The options strategy catalog with each hypothesis and parameters."""
    return services.options.strategies()


@router.get(
    "/structures",
    response_model=list[OptionStructureView],
    operation_id="listOptionStructures",
    dependencies=needs(Permission.READ),
)
def list_structures(services: ServicesDep) -> list[OptionStructureView]:
    """Structures a payoff can be drawn for, with the parameters each reads."""
    return services.options.structures()


@router.post(
    "/payoff",
    response_model=OptionPayoffView,
    operation_id="getOptionPayoff",
    dependencies=needs(Permission.READ),
)
def get_payoff(body: OptionPayoffRequest, services: ServicesDep) -> OptionPayoffView:
    """One unit of a structure picked from a stored chain by delta and days
    to expiry, and its profit at expiry over a range of underlying prices,
    with max loss, max gain and breakevens. Also its value today and, with
    ``priced_on``, on that day before expiry, from the pricing model. A
    read sent as a POST."""
    return services.options.payoff(body)


@router.get(
    "/covered-calls",
    response_model=CoveredCallsView,
    operation_id="getCoveredCallYields",
    dependencies=needs(Permission.READ),
)
def get_covered_calls(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    delta: Annotated[float, Query(gt=0.0, lt=1.0)] = 0.30,
    dte: Annotated[int, Query(ge=7, le=60)] = 30,
) -> CoveredCallsView:
    """Covered call yield on your holdings: for each stock the portfolio
    holds, the call nearest ``delta`` and ``dte`` days on its latest stored
    chain, its bid as premium, the yield over the spot and per year, and
    the contracts the shares cover. Research only, nothing is sold."""
    return services.options.covered_calls(portfolio_id, delta=delta, dte=dte)


@router.post(
    "/backtests",
    **JOB_CREATED,
    operation_id="startOptionsBacktest",
    dependencies=needs(Permission.LAB_RUN),
)
def start_backtest(
    body: OptionsBacktestRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Queue an options backtest on the stored chains, with its validation
    checks unless ``validation`` is false. Fetch it from ``GET
    /api/options/backtests/{job_id}/result``."""
    return accepted(services.options.submit_backtest(body, owner_id=principal.user_id), response)


@router.get(
    "/backtests/{job_id}/result",
    response_model=OptionsBacktestView,
    operation_id="getOptionsBacktestResult",
    dependencies=needs(Permission.READ),
)
def get_backtest_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> OptionsBacktestView:
    """The result of a succeeded options backtest job (409 until it has
    succeeded)."""
    return services.jobs.typed_result(job_id, OPTIONS_BACKTEST_JOB, OptionsBacktestView, principal)


# ---- strategies that run each day (REQ-LEAD-OPT-1) --------------------------------------

_RunId = Annotated[str, Path(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9_]+$")]


@router.get(
    "/runs",
    response_model=Page[OptionRunView],
    operation_id="listOptionRuns",
    dependencies=needs(Permission.READ),
)
def list_option_runs(
    services: ServicesDep,
    principal: PrincipalDep,
    page: PageDep,
    portfolio_id: Annotated[str | None, Query(max_length=64)] = None,
) -> Page[OptionRunView]:
    """Your options strategies that run each day, on paper or with real
    money: the last days, the orders with the worst loss of each, and what
    is still missing before real money."""
    return page_of(services.option_strategies.runs(principal, portfolio_id=portfolio_id), page)


@router.post(
    "/runs",
    response_model=OptionRunView,
    status_code=201,
    operation_id="startOptionPaperRun",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def start_option_paper_run(
    body: StartPaperRun, services: ServicesDep, principal: PrincipalDep
) -> OptionRunView:
    """Run an options strategy on paper each day, in a simulated portfolio
    of its own. It opens positions through the same checks, risk rules and
    tickets as real money. Without ``portfolio_id`` a portfolio is made."""
    return services.option_strategies.start_paper(principal, body)


@router.post(
    "/runs/evaluate",
    response_model=OptionStrategiesDayView,
    operation_id="evaluateOptionRuns",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def evaluate_option_runs(
    services: ServicesDep,
    principal: PrincipalDep,
    body: OptionStrategiesDayRequest | None = None,
) -> OptionStrategiesDayView:
    """One day of every running options strategy, now (the scheduler runs
    this after the option chains are stored). A day is done once."""
    return services.option_strategies.run_day(principal, body.as_of if body else None)


@router.get(
    "/runs/{run_id}",
    response_model=OptionRunView,
    operation_id="getOptionRun",
    dependencies=needs(Permission.READ),
)
def get_option_run(run_id: _RunId, services: ServicesDep, principal: PrincipalDep) -> OptionRunView:
    return services.option_strategies.run(principal, run_id)


@router.post(
    "/runs/{run_id}/stop",
    response_model=OptionRunView,
    operation_id="stopOptionRun",
    dependencies=needs(Permission.PAPER_MANAGE),
)
def stop_option_run(
    run_id: _RunId, body: StopRun, services: ServicesDep, principal: PrincipalDep
) -> OptionRunView:
    """Stop a strategy with a reason. Nothing new opens, and its open
    positions still close before their expiry."""
    return services.option_strategies.stop(principal, run_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
