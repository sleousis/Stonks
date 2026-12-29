"""Rank test jobs (REQ-LEAD-RANK-7, REQ-LAB-PERF-1): a factor, a formula or
one of your ranking systems split into buckets, each a book after costs."""

from __future__ import annotations

from fastapi import APIRouter, Response

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.factors import RANK_TEST_JOB, RankTestRequest
from stonks.app.jobs import Job
from stonks.app.rank_test_views import RankTestView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/factors/rank-tests",
    tags=["factors"],
    responses=PROBLEM_RESPONSES,
)


@router.post(
    "",
    **JOB_CREATED,
    operation_id="startRankTest",
    dependencies=needs(Permission.LAB_RUN),
)
def start_rank_test(
    body: RankTestRequest, response: Response, services: ServicesDep, principal: PrincipalDep
) -> Job:
    """Queue a rank test. Up to 5,000 names on daily bars, 1,000 on any
    other interval. It waits while the PC is short of memory. The window
    ends the day before the lab's lockbox, and the test counts as a trial of
    the factor, or of the ranking system and its copies."""
    return accepted(services.factors.submit_rank_test(body, owner_id=principal.user_id), response)


@router.get(
    "/{job_id}/result",
    response_model=RankTestView,
    operation_id="getRankTestResult",
)
def get_rank_test_result(
    job_id: str, services: ServicesDep, principal: PrincipalDep
) -> RankTestView:
    """Each bucket's yearly return after costs, its excess, names and
    turnover for the whole window and each half, with the trial count."""
    return services.jobs.typed_result(job_id, RANK_TEST_JOB, RankTestView, principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
