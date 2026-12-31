"""Raw trades and quotes of a few chosen tickers (docs/raw-trades.md,
REQ-LEAD-TICK-1, -2, -3)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.raw_trades import (
    RAW_TRADES_JOB,
    RawTradesPlanView,
    RawTradesRange,
    RawTradesResult,
    RawTradesView,
    SecondBarsView,
)
from stonks.app.serialize import UtcInput
from stonks.auth.policy import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/raw-trades",
    tags=["raw trades"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "",
    response_model=RawTradesView,
    operation_id="getRawTrades",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def get_raw_trades(services: ServicesDep, principal: PrincipalDep) -> RawTradesView:
    """What the store of raw trades and quotes holds against its limits of
    days and disk space, and whether the live stream feeds it. The switch,
    the tickers and the limits are system settings (``raw_trades.keep``,
    ``.tickers``, ``.max_days``, ``.max_gb``)."""
    return services.raw_trades.view(principal)


@router.post(
    "/plan",
    response_model=RawTradesPlanView,
    operation_id="planRawTrades",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def plan_raw_trades(
    body: RawTradesRange, services: ServicesDep, principal: PrincipalDep
) -> RawTradesPlanView:
    """What fetching a range of past US trades takes: the trading days, the
    calls of the data plan, and an estimate of trades, disk space and time.
    Fetches nothing."""
    return services.raw_trades.plan(principal, body)


@router.post(
    "/fetch",
    **JOB_CREATED,
    operation_id="startRawTradesFetch",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_fetch(
    body: RawTradesRange, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Fetch a range of past US trades in the background. A day that is here
    already is skipped. A data plan without trade history ends the job with a
    plain sentence."""
    return accepted(services.raw_trades.fetch(principal, body), response)


@router.get(
    "/jobs/{job_id}/result",
    response_model=RawTradesResult,
    operation_id="getRawTradesResult",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def get_result(job_id: str, services: ServicesDep, principal: PrincipalDep) -> RawTradesResult:
    """What a finished fetch stored (409 until the job succeeded)."""
    return services.jobs.typed_result(job_id, RAW_TRADES_JOB, RawTradesResult, principal)


@router.get(
    "/{ticker}/bars",
    response_model=SecondBarsView,
    operation_id="getSecondBars",
    dependencies=needs(Permission.READ),
)
def get_second_bars(
    ticker: Annotated[str, Path(max_length=40, description="instrument id, e.g. AAPL.US")],
    services: ServicesDep,
    principal: PrincipalDep,
    day: Annotated[date, Query(description="The UTC day.")],
    seconds: Annotated[int, Query(description="1, 5, 15 or 30.")] = 5,
    after: Annotated[
        UtcInput | None, Query(description="Start here instead of at the day's first trade.")
    ] = None,
) -> SecondBarsView:
    """Bars of 1, 5, 15 or 30 seconds built from the stored trades of one
    day, at most 3,600 at a time. For charts only: strategies decide on bars
    of one minute or longer. Today's trades are live prices of the data
    vendor, so only a person who may see those reads them (403)."""
    return services.raw_trades.bars(principal, ticker, day=day, seconds=seconds, after=after)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
