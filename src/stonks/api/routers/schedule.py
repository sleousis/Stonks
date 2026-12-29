"""The scheduler over HTTP: the schedule and run-now (behind auth),
readiness and liveness probes (public, check names only), and Prometheus
metrics (scrape token or loopback, see :class:`~stonks.api.deps.MetricsAccessConfig`)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from stonks.accounts import Role
from stonks.api.deps import OptionalPrincipalDep, ScopeDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES, problem
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.schedule import (
    JOB_RUNS_DEFAULT,
    JOB_RUNS_MAX,
    RECENT_RUNS_MAX,
    JobRunsView,
    MarketSessionsView,
    ProbeView,
    RunNowRequest,
    RunNowView,
    ScheduleView,
)
from stonks.auth import Permission
from stonks.scheduling.metrics import CONTENT_TYPE

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/schedule",
    tags=["schedule"],
    responses=PROBLEM_RESPONSES,
)
#: Public probes for orchestrators: status and check names, no details.
probes_router = APIRouter(route_class=SafeJSONRoute, prefix="/api/health", tags=["health"])
#: Public market hours for the signed-out landing page: calendar data, no user data.
public_router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/schedule",
    tags=["schedule"],
    responses=PROBLEM_RESPONSES,
)
#: ``GET /metrics``, mounted behind :func:`~stonks.api.deps.authorize_metrics`.
metrics_router = APIRouter(route_class=SafeJSONRoute)

_PROBE_RESPONSES: dict[int | str, dict[str, Any]] = {503: PROBLEM_RESPONSES[503]}


@router.get("", response_model=ScheduleView, operation_id="getSchedule")
def get_schedule(
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    limit: Annotated[int, Query(ge=1, le=RECENT_RUNS_MAX, description="recent runs")] = 50,
) -> ScheduleView:
    """Scheduled jobs with their next fire, and the most recent runs. A raw
    error in a run's ``detail`` (``error_detail``) is for admins only."""
    admin = principal is not None and principal.role == Role.ADMIN
    return services.schedule.overview(limit=limit, admin=admin)


@router.get("/jobs/{job}/runs", response_model=JobRunsView, operation_id="getScheduledJobRuns")
def get_job_runs(
    job: Annotated[str, Path(max_length=100)],
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    limit: Annotated[
        int, Query(ge=1, le=JOB_RUNS_MAX, description="runs, newest first")
    ] = JOB_RUNS_DEFAULT,
) -> JobRunsView:
    """One job's last runs (30 by default): state, start, duration, who
    started it and the plain error. Admins also get the raw error
    (``error_detail``) and the name of the admin who pressed Run now."""
    admin = principal is not None and principal.role == Role.ADMIN
    return services.schedule.job_runs(job, limit=limit, admin=admin)


#: How long a browser or proxy may reuse the public market hours.
MARKET_HOURS_MAX_AGE = 300


@public_router.get(
    "/market",
    response_model=MarketSessionsView,
    responses={503: PROBLEM_RESPONSES[503]},
    operation_id="getMarketHours",
)
def market_hours(
    request: Request, response: Response, services: ServicesDep
) -> MarketSessionsView | JSONResponse:
    """Today's and the next US market session (pre-open, open, close, from
    the exchange calendar with its holidays and early closes). Public: the
    signed-out landing page shows the real session from it. Calendar data
    only, cacheable for five minutes."""
    view = services.schedule.market_sessions()
    if view is None:
        return problem(request, 503, detail="market calendar unavailable")
    response.headers["Cache-Control"] = f"public, max-age={MARKET_HOURS_MAX_AGE}"
    return view


@router.post(
    "/{job}/run-now",
    status_code=202,
    response_model=RunNowView,
    operation_id="runScheduledJobNow",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_now(job: str, body: RunNowRequest, services: ServicesDep, scope: ScopeDep) -> RunNowView:
    """Run a scheduled job now (a ``manual:`` run, audited with its ``reason``). It runs in the
    background; its row shows up in ``GET /api/schedule``."""
    return services.schedule.run_now(scope, job, body)


def _probe_response(request: Request, view: ProbeView, what: str) -> ProbeView | JSONResponse:
    if view.ok:
        return view
    return problem(request, 503, detail=f"{what}: failing {', '.join(view.failing())}")


@probes_router.get(
    "/live",
    response_model=ProbeView,
    responses=_PROBE_RESPONSES,
    operation_id="getLiveness",
    summary="Liveness probe (process and hosted scheduler)",
)
def live(request: Request, services: ServicesDep) -> ProbeView | JSONResponse:
    # Answers before startup work ends (REQ-QUAL-RES-1); a failed start fails
    # it, so a supervisor restarts the process.
    gate = getattr(request.app.state, "startup", None)
    if gate is not None and gate.failed:
        return problem(request, 503, detail="startup failed", code="start_failed")
    return _probe_response(request, services.schedule.liveness(), "not live")


@probes_router.get(
    "/ready",
    response_model=ProbeView,
    responses=_PROBE_RESPONSES,
    operation_id="getReadiness",
    summary="Readiness probe (state migrated, lake present)",
)
def ready(request: Request, services: ServicesDep) -> ProbeView | JSONResponse:
    gate = getattr(request.app.state, "startup", None)
    if gate is not None and gate.state in ("starting", "failed"):
        code = "starting" if gate.starting else "start_failed"
        return problem(request, 503, detail=f"not ready: {gate.state}", code=code)
    return _probe_response(request, services.schedule.readiness(), "not ready")


@metrics_router.get("/metrics", include_in_schema=False)
def metrics(services: ServicesDep) -> Response:
    return PlainTextResponse(services.schedule.metrics(), media_type=CONTENT_TYPE)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router),
    Mount(probes_router, "public"),
    Mount(public_router, "public"),
    Mount(metrics_router, "metrics"),
)
