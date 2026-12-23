"""The quarterly controls review (owner decision PORT8, REQ-PORT-PRE-12):
the checklist an admin reads and signs off. Nothing blocks when it is late."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request

from stonks.api.deps import PrincipalDep, ServicesDep, client_ip, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.controls_review import ControlsReviewService, ControlsReviewView, SignOffRequest
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/controls-review",
    tags=["controls review"],
    responses=PROBLEM_RESPONSES,
)


def get_reviews(services: ServicesDep) -> ControlsReviewService:
    return ControlsReviewService(services.context)


ReviewsDep = Annotated[ControlsReviewService, Depends(get_reviews)]


@router.get(
    "",
    response_model=ControlsReviewView,
    operation_id="getControlsReview",
    dependencies=needs(Permission.SETTINGS_READ),
)
def get_controls_review(
    reviews: ReviewsDep,
    principal: PrincipalDep,
    quarter: Annotated[
        str | None, Query(pattern=r"^\d{4}-Q[1-4]$", description="default: this quarter")
    ] = None,
) -> ControlsReviewView:
    """The quarter's checklist: every risk limit in force with its value and
    last change, the halts that tripped in the quarter, the newest kill
    switch drill, and the sign-off when there is one."""
    return reviews.get(principal, quarter)


@router.post(
    "/sign-off",
    response_model=ControlsReviewView,
    operation_id="signOffControlsReview",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def sign_off_controls_review(
    body: SignOffRequest, request: Request, reviews: ReviewsDep, principal: PrincipalDep
) -> ControlsReviewView:
    """Record that you reviewed the quarter's controls (audited). The
    checklist as it reads now is kept with the sign-off."""
    return reviews.sign_off(principal, body, ip=client_ip(request))


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
