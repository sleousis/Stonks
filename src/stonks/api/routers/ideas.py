"""The monthly check of the built-in ideas (REQ-LEAD-IDEA-3): the job the
weekly ``ideas_recheck`` scheduler action starts, and the newest check of
each idea."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Body, Response
from pydantic import BaseModel

from stonks.api.deps import OptionalPrincipalDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.ideas_recheck import RECHECK_JOB, RecheckRequest, RecheckResultView
from stonks.app.jobs import Job
from stonks.app.serialize import UtcDatetime
from stonks.auth import Permission
from stonks.ideas.results import Standing

router = APIRouter(route_class=SafeJSONRoute, tags=["lab"], responses=PROBLEM_RESPONSES)


class IdeaCheckView(BaseModel):
    idea_id: str
    checked_at: UtcDatetime
    #: How the idea stands after the check (its stored standing when the
    #: check could not run).
    state: Standing
    #: The result moved beyond ``tolerance`` from the stored one.
    moved: bool
    #: What changed, in words, the standing first. Empty when nothing moved.
    changes: list[str]
    tolerance: float
    window_start: date | None
    window_end: date | None
    #: A plain sentence when the check could not run.
    error: str | None


@router.post(
    "/api/ideas/recheck",
    **JOB_CREATED,
    operation_id="startIdeasRecheck",
    dependencies=needs(Permission.LAB_RUN),
)
def start_recheck(
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
    body: Annotated[RecheckRequest | None, Body()] = None,
) -> Job:
    """Queue a check of the built-in ideas on current data: every idea not
    checked in ``every_days`` days, or the ideas of ``ids`` now. Fetch the
    result from ``GET /api/ideas/recheck/jobs/{job_id}/result``."""
    job = services.ideas_recheck.submit(body or RecheckRequest(), owner_id=principal.user_id)
    return accepted(job, response)


@router.get(
    "/api/ideas/recheck/jobs/{job_id}/result",
    response_model=RecheckResultView,
    operation_id="getIdeasRecheckResult",
)
def get_recheck_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> RecheckResultView:
    """The result of a succeeded check job (409 until it has succeeded):
    the ideas checked, moved and failed."""
    return services.jobs.typed_result(job_id, RECHECK_JOB, RecheckResultView, principal)


@router.get(
    "/api/ideas/checks",
    response_model=list[IdeaCheckView],
    operation_id="listIdeaChecks",
)
def list_checks(services: ServicesDep) -> list[IdeaCheckView]:
    """The newest check of each built-in idea: its date, how it stands and,
    when its result moved, what changed."""
    return [
        IdeaCheckView(
            idea_id=c.idea_id,
            checked_at=c.checked_at,
            state=c.state,
            moved=c.moved,
            changes=list(c.changes),
            tolerance=c.tolerance,
            window_start=c.window_start,
            window_end=c.window_end,
            error=c.error,
        )
        for c in services.ideas_recheck.latest().values()
    ]


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
