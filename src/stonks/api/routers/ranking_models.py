"""Trained ranking models (REQ-LEAD-RANK-18): train one at several cutoffs
and use it as a factor in a ranking system. Another person's model is a 404,
admins included."""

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
from stonks.app.ranking_models import RankingModelCreate, RankingModelTrain, RankingModelView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/factors/ranking-models",
    tags=["factors"],
    responses=PROBLEM_RESPONSES,
)

ModelId = Annotated[str, Path(max_length=64)]


@router.get("", response_model=Page[RankingModelView], operation_id="listRankingModels")
def list_ranking_models(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[RankingModelView]:
    """Your ranking models with their dated versions, oldest first."""
    return page_of(services.ranking_models.models(principal), page)


@router.post(
    "",
    status_code=201,
    response_model=RankingModelView,
    operation_id="createRankingModel",
    dependencies=needs(Permission.LAB_RUN),
)
def create_ranking_model(
    body: RankingModelCreate, services: ServicesDep, principal: PrincipalDep
) -> RankingModelView:
    """Save what a ranking model learns from and its cutoff days. Train it
    next. Names are unique per person (409)."""
    return services.ranking_models.create(principal, body)


@router.get("/{model_id}", response_model=RankingModelView, operation_id="getRankingModel")
def get_ranking_model(
    model_id: ModelId, services: ServicesDep, principal: PrincipalDep
) -> RankingModelView:
    return services.ranking_models.get(principal, model_id)


@router.delete(
    "/{model_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteRankingModel",
    dependencies=needs(Permission.LAB_RUN),
)
def delete_ranking_model(
    model_id: ModelId, services: ServicesDep, principal: PrincipalDep
) -> Response:
    """Delete a model and its files. A 409 while a ranking system uses it."""
    services.ranking_models.delete(principal, model_id)
    return Response(status_code=204)


@router.post(
    "/{model_id}/train",
    **JOB_CREATED,
    operation_id="trainRankingModel",
    dependencies=needs(Permission.LAB_RUN),
)
def train_ranking_model(
    model_id: ModelId,
    body: RankingModelTrain,
    response: Response,
    services: ServicesDep,
    principal: PrincipalDep,
) -> Job:
    """Queue the training of the versions the model still misses, one per
    cutoff. ``through`` moves the last cutoff first."""
    return accepted(services.ranking_models.submit_train(principal, model_id, body), response)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
