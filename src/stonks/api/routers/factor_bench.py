"""Factor bench jobs (REQ-UNIV-FAC-21): many factors scored at once on one
universe, each labelled alive, reversed or dead, with its cost beside it."""

from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.factor_bench_views import FactorBenchView
from stonks.app.factors import FACTOR_BENCH_JOB, FactorBenchRequest
from stonks.app.jobs import Job
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/factors/bench",
    tags=["factors"],
    responses=PROBLEM_RESPONSES,
)


@router.post(
    "",
    **JOB_CREATED,
    operation_id="startFactorBench",
    dependencies=needs(Permission.LAB_RUN),
)
def start_factor_bench(
    body: FactorBenchRequest, response: Response, services: ServicesDep, principal: PrincipalDep
) -> Job:
    """Queue a factor bench: every named factor scored on one universe. Up
    to 5,000 names on daily bars, 1,000 on any other interval, and 400
    factors. It waits while the PC is short of memory. The window ends the
    day before the lab's lockbox, and every factor counts as a trial."""
    return accepted(services.factors.submit_bench(body, owner_id=principal.user_id), response)


@router.get(
    "/{job_id}/result",
    response_model=FactorBenchView,
    operation_id="getFactorBenchResult",
)
def get_factor_bench_result(
    job_id: str, services: ServicesDep, principal: PrincipalDep
) -> FactorBenchView:
    """Each factor's label, its score by horizon and by year, its yearly
    return before and after costs, the factors most like it, and the groups
    that make the same bet."""
    return services.jobs.typed_result(job_id, FACTOR_BENCH_JOB, FactorBenchView, principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
