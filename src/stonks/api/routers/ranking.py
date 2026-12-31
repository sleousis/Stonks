"""Ranking systems (REQ-LEAD-RANK-1): keep your own trees of factors or
formulas with weights, groups and directions, and score a universe with one
from 0 to 100. Another person's system is a 404, admins included."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path, Response

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.ranking import (
    RANKING_EXPLAIN_JOB,
    RANKING_SCORES_JOB,
    RankingExplainRequest,
    RankingExplainView,
    RankingHistoryView,
    RankingScoresRequest,
    RankingScoresView,
    RankingSystemCreate,
    RankingSystemUpdate,
    RankingSystemView,
)
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/factors/rankings",
    tags=["factors"],
    responses=PROBLEM_RESPONSES,
)

RankingId = Annotated[str, Path(max_length=64)]


@router.get("", response_model=Page[RankingSystemView], operation_id="listRankingSystems")
def list_rankings(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[RankingSystemView]:
    """Your ranking systems, oldest first."""
    return page_of(services.ranking.list(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=RankingSystemView,
    operation_id="createRankingSystem",
    dependencies=needs(Permission.LAB_RUN),
)
def create_ranking(
    body: RankingSystemCreate, services: ServicesDep, principal: PrincipalDep
) -> RankingSystemView:
    """Save a ranking system: up to 50 factors or formulas in weighted
    groups. Names are unique per person (409). A factor that is neither a
    library id, a valid formula nor one of your ranking models is a 422.
    ``copy_of`` makes a copy of one of your systems, and rank tests of both
    count together."""
    return services.ranking.create(principal, body)


@router.get("/{ranking_id}", response_model=RankingSystemView, operation_id="getRankingSystem")
def get_ranking(
    ranking_id: RankingId, services: ServicesDep, principal: PrincipalDep
) -> RankingSystemView:
    return services.ranking.get(principal, ranking_id)


@router.patch(
    "/{ranking_id}",
    response_model=RankingSystemView,
    operation_id="updateRankingSystem",
    dependencies=needs(Permission.LAB_RUN),
)
def update_ranking(
    ranking_id: RankingId,
    body: RankingSystemUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RankingSystemView:
    """Rename a ranking system, replace its tree, or both. A changed tree
    becomes the next numbered version. Strategies keep the version they were
    tested with."""
    return services.ranking.update(principal, ranking_id, body)


@router.delete(
    "/{ranking_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteRankingSystem",
    dependencies=needs(Permission.LAB_RUN),
)
def delete_ranking(
    ranking_id: RankingId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    services.ranking.delete(principal, ranking_id)
    return Response(status_code=204)


@router.get(
    "/{ranking_id}/versions",
    response_model=RankingHistoryView,
    operation_id="getRankingVersions",
    dependencies=needs(Permission.READ),
)
def ranking_versions(
    ranking_id: RankingId, services: ServicesDep, principal: PrincipalDep
) -> RankingHistoryView:
    """Every version of a ranking system, newest first, and the strategies
    that hold one. ``rks_...@3`` names the third wherever a factor id goes."""
    return services.ranking.history(principal, ranking_id)


@router.post(
    "/{ranking_id}/scores/jobs",
    **JOB_CREATED,
    operation_id="startRankingScores",
    dependencies=needs(Permission.READ),
)
def start_ranking_scores(
    ranking_id: RankingId,
    body: RankingScoresRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """The same scores as a background job you can follow and cancel, for a
    big universe or slow factors (at most 5,000 names)."""
    return accepted(services.ranking.submit_scores(principal, ranking_id, body), response)


@router.get(
    "/{ranking_id}/scores/jobs/{job_id}/result",
    response_model=RankingScoresView,
    operation_id="getRankingScoresResult",
    dependencies=needs(Permission.READ),
)
def get_ranking_scores_result(
    ranking_id: RankingId, job_id: str, services: ServicesDep, principal: PrincipalDep
) -> RankingScoresView:
    """The scores of a succeeded job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, RANKING_SCORES_JOB, RankingScoresView, principal)


@router.post(
    "/{ranking_id}/scores",
    response_model=RankingScoresView,
    operation_id="getRankingScores",
    dependencies=needs(Permission.READ),
)
def ranking_scores(
    ranking_id: RankingId,
    body: RankingScoresRequest,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RankingScoresView:
    """Each universe name's score from 0 (worst) to 100 (best) known at the
    close of ``as_of``, best first, with how many of the system's factors
    each name lacked. Once it takes longer than a request may, a 409
    ``needs_job``."""
    return services.ranking.scores(principal, ranking_id, body)


@router.post(
    "/{ranking_id}/explain",
    response_model=RankingExplainView,
    operation_id="explainRankingScore",
    dependencies=needs(Permission.READ),
)
def explain_ranking_score(
    ranking_id: RankingId,
    body: RankingExplainRequest,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RankingExplainView:
    """Why one name has its score: each factor's value, rank, weight,
    evidence grade and filing date, and the part of the score it adds. The
    parts add up to the score. Once it takes longer than a request may, a 409
    ``needs_job``."""
    return services.ranking.explain(principal, ranking_id, body)


@router.post(
    "/{ranking_id}/explain/jobs",
    **JOB_CREATED,
    operation_id="startRankingExplain",
    dependencies=needs(Permission.READ),
)
def start_ranking_explain(
    ranking_id: RankingId,
    body: RankingExplainRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """The same parts as a background job you can follow and cancel, for a
    big universe or slow factors (at most 5,000 names)."""
    return accepted(services.ranking.submit_explain(principal, ranking_id, body), response)


@router.get(
    "/{ranking_id}/explain/jobs/{job_id}/result",
    response_model=RankingExplainView,
    operation_id="getRankingExplainResult",
    dependencies=needs(Permission.READ),
)
def get_ranking_explain_result(
    ranking_id: RankingId, job_id: str, services: ServicesDep, principal: PrincipalDep
) -> RankingExplainView:
    """The parts from a succeeded job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, RANKING_EXPLAIN_JOB, RankingExplainView, principal)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
