"""The filing review: a person checks stored figures against the filings
themselves (REQ-LEAD-HIST-16). Admins only."""

from __future__ import annotations

from fastapi import APIRouter

from stonks.api.deps import PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.filing_reviews import FigureReading, FilingReviewDraw, FilingReviewView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/filing-review",
    tags=["ingest"],
    responses=PROBLEM_RESPONSES,
    dependencies=needs(Permission.OPERATIONS_RUN),
)


@router.get("", response_model=FilingReviewView | None, operation_id="getFilingReview")
def get_filing_review(services: ServicesDep) -> FilingReviewView | None:
    """The newest draw of filings to check by hand, what was read so far,
    the score against 148 of 150, and the share of values as first filed
    that the data vendor now reports otherwise. A stored value is null until
    a person has read the figure. Null before the first draw."""
    return services.filing_reviews.latest()


@router.post("", response_model=FilingReviewView, operation_id="drawFilingReview")
def draw_filing_review(
    body: FilingReviewDraw, services: ServicesDep, principal: PrincipalDep
) -> FilingReviewView:
    """Draw 30 filings at random among the fixed 200 companies, 10 of them
    later corrected, with five figures each. Refused (409) while the newest
    draw has readings, unless ``replace`` is true."""
    return services.filing_reviews.draw(actor=principal.actor, replace=body.replace)


@router.put(
    "/figures/{figure_id}", response_model=FilingReviewView, operation_id="readFilingFigure"
)
def read_filing_figure(
    figure_id: int, body: FigureReading, services: ServicesDep, principal: PrincipalDep
) -> FilingReviewView:
    """Keep the amount a person read in the filing. Every reading is kept
    and the newest one counts."""
    return services.filing_reviews.read(figure_id, body.reading, actor=principal.actor)


MOUNTS = (Mount(router),)
