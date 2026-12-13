"""Retention and quarantined bars (docs/retention.md, REQ-QUAL-PRIV-2,
REQ-DATA-QUAL-12)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.data_rules import (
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

router = APIRouter(route_class=SafeJSONRoute, tags=["data rules"], responses=PROBLEM_RESPONSES)


def get_retention(services: ServicesDep) -> RetentionService:
    return RetentionService(services.context)


def get_quarantine(services: ServicesDep) -> QuarantineService:
    return QuarantineService(services.context)


RetentionDep = Annotated[RetentionService, Depends(get_retention)]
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
    ticker: str | None = None,
    include_released: bool = False,
) -> Page[QuarantinedBarView]:
    """Bars the ingest quality checks kept out of the bar store, newest
    first, one page at a time. Released ones only with ``include_released``."""
    return quarantine.list(
        principal,
        ticker=ticker,
        include_released=include_released,
        limit=page.limit,
        offset=page.offset,
    )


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
