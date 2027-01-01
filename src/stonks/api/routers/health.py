from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel

from stonks.api.deps import OptionalPrincipalDep, PrincipalDep, ServicesDep, SignedInDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import bounded
from stonks.app.operations import HealthReportView
from stonks.app.ownership import sees_all
from stonks.app.price_checks import PriceCheckRunBody, PriceCheckRunView, PriceCheckView
from stonks.app.records import RecordUpdatesView
from stonks.app.reruns import RealMoneyRecordsView, RerunBody, TrialRerunsView
from stonks.app.sample_checks import SampleCheckRunBody, SampleCheckRunView, SampleCheckView
from stonks.auth import Permission

#: Public liveness probe.
router = APIRouter(route_class=SafeJSONRoute, prefix="/api/health", tags=["health"])
#: The full report reads the stores, so it sits behind auth like other reads.
report_router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/health",
    tags=["health"],
    responses=PROBLEM_RESPONSES,
)


class HealthRunRequest(BaseModel):
    #: Freshness check tickers; default ``[production].universe``.
    tickers: list[str] | None = None


class Health(BaseModel):
    status: str
    #: The running version, for signed-in callers only (REQ-OPS-HLT-6);
    #: null for anyone else, so the open probe does not tell the world
    #: which release to attack.
    version: str | None = None
    #: Some block is degraded (P49), from the last checks: the app serves,
    #: slower or with older values. The status stays "ok"; the signed-in
    #: health report lists each block.
    degraded: bool = False
    #: Only in the deployer's rehearsal: the commit this serve runs, so the
    #: rehearsal knows it reached its own process (auto deploy finding 14).
    rehearsal_sha: str | None = None


def _version() -> str:
    try:
        return version("stonks")
    except PackageNotFoundError:  # pragma: no cover - source checkout without install
        return "0.0.0"


@router.get("", response_model=Health, operation_id="getHealth", summary="Liveness probe")
def health(services: ServicesDep, caller: SignedInDep) -> Health:
    from stonks.api.app import rehearsal_mode

    rehearsal_sha = None
    if rehearsal_mode():
        import os

        from stonks.autodeploy.contract import RELEASE_SHA_ENV

        rehearsal_sha = os.environ.get(RELEASE_SHA_ENV) or None
    return Health(
        status="ok",
        version=_version() if caller is not None else None,
        degraded=bool(services.degraded.blocks(fresh=False)),
        rehearsal_sha=rehearsal_sha,
    )


@report_router.get("/report", response_model=HealthReportView, operation_id="getHealthReport")
def health_report(
    services: ServicesDep,
    response: Response,
    principal: OptionalPrincipalDep,
    tickers: Annotated[
        list[str] | None,
        Query(description="freshness check tickers; default [production].universe"),
    ] = None,
) -> HealthReportView:
    """Every ``stonks health`` check: bar freshness, stuck ticks and ingest
    runs, recent ingest failures, open halts. Always 200; see ``healthy``.
    ``degraded_blocks`` lists each slow or offline block with a sentence
    (P49): a stale backfill status, slow state queries, an offline
    assistant model, a lab job with no progress.
    Read-only: it never opens or clears the operational halt."""
    admin = sees_all(principal)
    return bounded(
        services,
        response,
        "health-report",
        lambda: services.operations.health_report(tickers, principal=principal),
        # admins read raw errors, so their last known answer is their own
        key=(admin, tuple(tickers) if tickers is not None else None),
        what="the health report",
    )


@report_router.post(
    "/run",
    response_model=HealthReportView,
    operation_id="runHealthChecks",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_health_checks(
    body: HealthRunRequest, services: ServicesDep, principal: PrincipalDep
) -> HealthReportView:
    """The scheduled health job: every check, then the global operational
    halt is opened on stale data or a stuck run and cleared when the checks
    pass again. The caller is recorded as the actor."""
    return services.operations.run_health(body.tickers, actor=principal.scope.actor)


@report_router.get(
    "/price-check",
    response_model=PriceCheckView | None,
    operation_id="getPriceCheck",
)
def latest_price_check(
    services: ServicesDep, principal: OptionalPrincipalDep
) -> PriceCheckView | None:
    """The newest second-source price check (roadmap 23.6): each held and
    signalled ticker's vendor close and adjusted return against a second
    source, and the tickers whose opening orders the tick holds. Null
    before the first check."""
    return services.price_checks.latest(principal)


@report_router.post(
    "/price-check/run",
    response_model=PriceCheckRunView,
    operation_id="runPriceCheck",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_price_check(body: PriceCheckRunBody, services: ServicesDep) -> PriceCheckRunView:
    """The scheduled price check job: compare now and store the result. A
    systematic gap opens the global operational halt. Skips while
    ``[production.price_check] enabled = false``."""
    return services.price_checks.run(body.as_of)


@report_router.get(
    "/sample-check",
    response_model=SampleCheckView | None,
    operation_id="getSampleCheck",
)
def latest_sample_check(services: ServicesDep) -> SampleCheckView | None:
    """The newest monthly sample check of stored history (REQ-LEAD-HIST-13):
    the match rate of stored prices, splits and dividends against a second
    price source and of stored statement values against the SEC's figures
    as filed, each with its gate and misses. Null before the first run."""
    return services.sample_checks.latest()


@report_router.post(
    "/sample-check/run",
    response_model=SampleCheckRunView,
    operation_id="runSampleCheck",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_sample_check(body: SampleCheckRunBody, services: ServicesDep) -> SampleCheckRunView:
    """The scheduled sample check job: draw and compare a sample when the
    last run is a month old (or now with ``force``) and store both match
    rates. Skips while ``[production.sample_check] enabled = false``."""
    return services.sample_checks.run(force=body.force)


@report_router.post(
    "/real-money-records/run",
    response_model=RealMoneyRecordsView,
    operation_id="runRealMoneyRecords",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_real_money_records(body: RerunBody, services: ServicesDep) -> RealMoneyRecordsView:
    """The scheduled record of each real-money portfolio after a session:
    its own return, its model book's and its replayed test's, with the gap
    between them split by cause (REQ-LEAD-GAP-1, -10). It sends no order."""
    return services.reruns.record_real_money(body.as_of)


@report_router.post(
    "/trial-reruns/run",
    response_model=TrialRerunsView,
    operation_id="runTrialReruns",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_trial_reruns(body: RerunBody, services: ServicesDep) -> TrialRerunsView:
    """The weekly rerun of each strategy on trial over its days on trial
    (REQ-LEAD-GAP-9). It counts no look and changes no strategy."""
    return services.reruns.trial_reruns(body.as_of)


@report_router.post(
    "/public-records/run",
    response_model=RecordUpdatesView,
    operation_id="runRecordUpdates",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def run_record_updates(services: ServicesDep) -> RecordUpdatesView:
    """The daily job of public records: each is written again once after
    each month end, whatever its result, and the files of people who are
    leaving go. It makes no record public (REQ-LEAD-PUB-7)."""
    return services.records.update_published()


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(report_router),
    Mount(router, "public"),
)
