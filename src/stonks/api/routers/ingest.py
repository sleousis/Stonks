from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import OptionalPrincipalDep, PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.backfill_job import (
    BackfillFailedUnitView,
    BackfillReasonBody,
    BackfillRetryBody,
    BackfillRetryView,
    BackfillStartBody,
    BackfillStatusView,
)
from stonks.app.backfill_topup import (
    BACKFILL_TOPUP_JOB,
    BackfillTopupRequest,
    BackfillTopupView,
)
from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView, IngestRunView
from stonks.app.jobs import Job
from stonks.app.pagination import Page
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/ingest",
    tags=["ingest"],
    responses=PROBLEM_RESPONSES,
)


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


# ---- the full backfill inside the app (docs/backfill.md) ------------------------------


@router.get(
    "/backfill/status",
    response_model=BackfillStatusView,
    operation_id="getBackfillStatus",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def get_backfill_status(services: ServicesDep) -> BackfillStatusView:
    """Per phase progress, today's calls, the days left at the budget, and
    whether the in-app backfill is running or paused."""
    return services.backfill.status()


@router.post(
    "/backfill/start",
    response_model=BackfillStatusView,
    operation_id="startBackfill",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_backfill(
    body: BackfillStartBody, services: ServicesDep, principal: PrincipalDep
) -> BackfillStatusView:
    """Start the full backfill inside the app (needs ``[ingest.backfill]
    run_in_app``). It resumes where the last run stopped. Audited with the
    ``reason``. 409 while the lake's disk is too full."""
    return services.backfill.start(body.request(), actor=principal.scope.actor, reason=body.reason)


@router.post(
    "/backfill/pause",
    response_model=BackfillStatusView,
    operation_id="pauseBackfill",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def pause_backfill(
    body: BackfillReasonBody, services: ServicesDep, principal: PrincipalDep
) -> BackfillStatusView:
    """Pause the in-app backfill once its batch in flight is stored.
    Audited with the ``reason``."""
    return services.backfill.pause(actor=principal.scope.actor, reason=body.reason)


@router.post(
    "/backfill/resume",
    response_model=BackfillStatusView,
    operation_id="resumeBackfill",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def resume_backfill(
    body: BackfillReasonBody, services: ServicesDep, principal: PrincipalDep
) -> BackfillStatusView:
    """Resume a paused in-app backfill with the phases it was started with.
    Audited with the ``reason``. 409 while the lake's disk is too full."""
    return services.backfill.resume(actor=principal.scope.actor, reason=body.reason)


@router.get(
    "/backfill/failed",
    response_model=Page[BackfillFailedUnitView],
    operation_id="listBackfillFailedUnits",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def list_backfill_failed_units(
    services: ServicesDep, page: PageDep, phase: str | None = None
) -> Page[BackfillFailedUnitView]:
    """The parts of the backfill given up on, each with its last error, by
    phase and newest first. ``phase`` limits them to one phase."""
    return services.backfill.failed_units([phase] if phase else None, page)


@router.post(
    "/backfill/retry",
    response_model=BackfillRetryView,
    operation_id="retryBackfill",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def retry_backfill(
    body: BackfillRetryBody, services: ServicesDep, principal: PrincipalDep
) -> BackfillRetryView:
    """Give the failed parts of ``phases`` (default: every phase) new
    attempts. A running backfill gets to them by itself, else they wait for
    the next run. Audited with the ``reason``."""
    return services.backfill.retry(body.phases, actor=principal.scope.actor, reason=body.reason)
