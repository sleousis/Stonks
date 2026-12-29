"""Retention, quarantined bars and what our data holds back
(docs/retention.md, REQ-QUAL-PRIV-2, REQ-DATA-QUAL-11, -12,
REQ-DATA-FRESH-8)."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.data_holds import DataHoldsService, DataHoldsView
from stonks.app.data_rules import (
    QualityDayView,
    QuarantinedBarView,
    QuarantineReleaseRequest,
    QuarantineService,
    RetentionRequest,
    RetentionRunView,
    RetentionService,
    RetentionTableRow,
)
from stonks.app.operations import DataJobView
from stonks.app.pagination import Page
from stonks.auth import Permission
from stonks.ingest.quality_config import QuarantineReason

router = APIRouter(route_class=SafeJSONRoute, tags=["data rules"], responses=PROBLEM_RESPONSES)


def get_retention(services: ServicesDep) -> RetentionService:
    return RetentionService(services.context)


def get_data_holds(services: ServicesDep) -> DataHoldsService:
    return DataHoldsService(services.context)


def get_quarantine(services: ServicesDep) -> QuarantineService:
    return QuarantineService(services.context)


RetentionDep = Annotated[RetentionService, Depends(get_retention)]
DataHoldsDep = Annotated[DataHoldsService, Depends(get_data_holds)]
QuarantineDep = Annotated[QuarantineService, Depends(get_quarantine)]


@router.get(
    "/api/ops/retention",
    response_model=list[RetentionTableRow],
    operation_id="getRetentionTable",
    dependencies=needs(Permission.SETTINGS_READ),
)
def get_retention_table(
    retention: RetentionDep, principal: PrincipalDep
) -> list[RetentionTableRow]:
    """How long each kind of record is kept and what removes it."""
    return retention.table(principal)


@router.post(
    "/api/ops/retention",
    response_model=RetentionRunView,
    operation_id="runRetention",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_retention(
    body: RetentionRequest, retention: RetentionDep, principal: PrincipalDep
) -> RetentionRunView:
    """Apply the retention table now (the daily ``retention`` job calls
    this). ``dry_run`` counts what would go and changes nothing."""
    return retention.run(principal, body)


@router.get(
    "/api/data/holds",
    response_model=DataHoldsView,
    operation_id="getDataHolds",
    dependencies=needs(Permission.READ),
)
def get_holds(holds: DataHoldsDep, principal: PrincipalDep) -> DataHoldsView:
    """What our data is holding back: the halt that stale or disputed prices
    opened, the buys left out for want of a good price, and the tickers your
    portfolios hold. Each names its tickers, the reason and your portfolios
    with PAPER or LIVE."""
    return holds.view(principal)


@router.get(
    "/api/data/jobs",
    response_model=list[DataJobView],
    operation_id="listDataJobs",
    dependencies=needs(Permission.READ),
)
def list_data_jobs(services: ServicesDep) -> list[DataJobView]:
    """How long ago each scheduled data job (prices, splits and dividends,
    universes, calendars, borrow rates) last succeeded."""
    return services.operations.data_jobs()


@router.get(
    "/api/data/quarantine",
    response_model=Page[QuarantinedBarView],
    operation_id="listQuarantinedBars",
    dependencies=needs(Permission.READ),
)
def list_quarantined_bars(
    quarantine: QuarantineDep,
    principal: PrincipalDep,
    page: PageDep,
    ticker: Annotated[str | None, Query(max_length=40)] = None,
    include_released: bool = False,
    start: Annotated[date | None, Query(description="Bars of this day or later.")] = None,
    end: Annotated[date | None, Query(description="Bars of this day or earlier.")] = None,
    reason: Annotated[
        QuarantineReason | None, Query(description="Only bars set aside for this reason.")
    ] = None,
) -> Page[QuarantinedBarView]:
    """Bars the ingest quality checks kept out of the bar store, newest
    first, one page at a time: by ticker, by the bar's own day and by
    reason. Released ones only with ``include_released``."""
    return quarantine.list(
        principal,
        ticker=ticker,
        include_released=include_released,
        start=start,
        end=end,
        reason=reason,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/api/data/quality/days",
    response_model=list[QualityDayView],
    operation_id="listQualityDays",
    dependencies=needs(Permission.READ),
)
def list_quality_days(
    quarantine: QuarantineDep,
    principal: PrincipalDep,
    days: Annotated[int, Query(ge=1, le=366, description="How many days back.")] = 30,
) -> list[QualityDayView]:
    """What the price checks found per day: prices set aside by reason, and
    warnings about a whole series by kind. Newest first, quiet days left out."""
    return quarantine.days(principal, days=days)


@router.post(
    "/api/data/quarantine/{bar_id}/release",
    response_model=QuarantinedBarView,
    operation_id="releaseQuarantinedBar",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def release_quarantined_bar(
    bar_id: int,
    body: QuarantineReleaseRequest,
    request: Request,
    quarantine: QuarantineDep,
    principal: PrincipalDep,
) -> QuarantinedBarView:
    """Write a quarantined bar into the bar store (admins only, with a
    reason; audited as ``quarantine.released``)."""
    return quarantine.release(principal, bar_id, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
