from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import OptionalPrincipalDep, PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.backfill_job import (
    BackfillFailedUnitView,
    BackfillPreviewView,
    BackfillReasonBody,
    BackfillRetryBody,
    BackfillRetryView,
    BackfillStartBody,
    BackfillStatusView,
)
from stonks.app.backfill_topup import (
    BACKFILL_TOPUP_JOB,
    BackfillTopupStart,
    BackfillTopupView,
)
from stonks.app.ingest import INGEST_JOB, IngestResultView, IngestRunView, IngestStart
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
    principal: OptionalPrincipalDep,
    kind: str | None = None,
    status: str | None = None,
) -> Page[IngestRunView]:
    """The ingest ledger, newest first, with each bar run's quality summary.
    ``error`` is a plain sentence. The raw vendor error (``error_detail``)
    is returned to admins only."""
    return services.ingest.runs(
        kind=kind, status=status, limit=page.limit, offset=page.offset, principal=principal
    )


@router.post(
    "/runs",
    **JOB_CREATED,
    operation_id="startIngest",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_ingest(
    body: IngestStart, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue an ingest run; poll ``/api/jobs/{id}`` or stream its events.
    At most ``[ingest.requests] max_tickers`` tickers, and no date in the
    future (422 otherwise). Writes an ``ingest.start`` audit row with the
    ``reason``, which a person has to give."""
    return accepted(services.ingest.submit_as(body, principal), response)


@router.post(
    "/jobs/{job_id}/cancel",
    response_model=Job,
    operation_id="cancelIngest",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def cancel_ingest(job_id: str, services: ServicesDep, principal: PrincipalDep) -> Job:
    """Cancel an ingest job. A queued one never runs; a running one stops
    once the ticker in flight is stored and ends ``cancelled``. Writes an
    ``ingest.cancel`` audit row. Another kind of job is a 404."""
    return services.jobs.cancel(job_id, principal, kind=INGEST_JOB)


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
    body: BackfillTopupStart, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue the backfill's daily top-up on the lake writer (the scheduler's
    ``backfill_topup`` job); poll ``/api/jobs/{id}``. Audited with the
    ``reason``, which a person has to give."""
    return accepted(services.backfill_topup.submit_as(body, principal), response)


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


@router.get(
    "/backfill/preview",
    response_model=BackfillPreviewView,
    operation_id="previewBackfillPhase",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def preview_backfill_phase(phase: str, services: ServicesDep) -> BackfillPreviewView:
    """What a phase that runs on request only (``insider_lines``) would read
    again, with its requests and hours. Nothing runs. 422 for any other
    phase."""
    return services.backfill.preview(phase)


@router.post(
    "/backfill/start",
    response_model=BackfillStatusView,
    status_code=202,
    operation_id="startBackfill",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def start_backfill(
    body: BackfillStartBody, services: ServicesDep, principal: PrincipalDep, response: Response
) -> BackfillStatusView:
    """Start the full backfill inside the app (needs ``[ingest.backfill]
    run_in_app``). It resumes where the last run stopped. Audited with the
    ``reason``. 409 while the lake's disk is too full. 202: it runs in the
    background, and ``Location`` names its status (REQ-API-JOBS-2)."""
    status = services.backfill.start(
        body.request(), actor=principal.scope.actor, reason=body.reason
    )
    response.headers["Location"] = "/api/ingest/backfill/status"
    return status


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


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
