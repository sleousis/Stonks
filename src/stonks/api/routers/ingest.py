from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import OptionalPrincipalDep, PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.app.backfill_topup import (
    BACKFILL_TOPUP_JOB,
    BackfillTopupRequest,
    BackfillTopupView,
)
from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView, IngestRunView
from stonks.app.jobs import Job
from stonks.app.pagination import Page
from stonks.auth import Permission

router = APIRouter(prefix="/api/ingest", tags=["ingest"], responses=PROBLEM_RESPONSES)


@router.get("/runs", response_model=Page[IngestRunView], operation_id="listIngestRuns")
def list_runs(
    services: ServicesDep,
    page: PageDep,
    kind: str | None = None,
    status: str | None = None,
) -> Page[IngestRunView]:
    return services.ingest.runs(kind=kind, status=status, limit=page.limit, offset=page.offset)


@router.post(
    "/runs",
    **JOB_CREATED,
    operation_id="startIngest",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_ingest(
    body: IngestRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue an ingest run; poll ``/api/jobs/{id}`` or stream its events."""
    return accepted(services.ingest.submit(body, owner_id=principal.user_id), response)


@router.get(
    "/jobs/{job_id}/result", response_model=IngestResultView, operation_id="getIngestResult"
)
def get_ingest_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> IngestResultView:
    """The result of a succeeded ingest job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, INGEST_JOB, IngestResultView, principal)


@router.post(
    "/backfill/topup",
    **JOB_CREATED,
    operation_id="startBackfillTopup",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_backfill_topup(
    body: BackfillTopupRequest, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue the backfill's daily top-up on the lake writer (the scheduler's
    ``backfill_topup`` job); poll ``/api/jobs/{id}``."""
    return accepted(services.backfill_topup.submit(body, owner_id=principal.user_id), response)


@router.get(
    "/backfill/topup/{job_id}/result",
    response_model=BackfillTopupView,
    operation_id="getBackfillTopupResult",
)
def get_backfill_topup_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> BackfillTopupView:
    """The result of a succeeded top-up job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, BACKFILL_TOPUP_JOB, BackfillTopupView, principal)
