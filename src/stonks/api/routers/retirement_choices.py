"""What to do with a retired strategy's positions (REQ-STRAT-XA-2): your
open questions and your answer. Another person's question is a 404."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Path

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.pagination import Page, page_of
from stonks.app.retirement_choices import RetirementChoiceAnswer, RetirementChoiceView
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/retirement-choices",
    tags=["retirement-choices"],
    responses=PROBLEM_RESPONSES,
)

ChoiceId = Annotated[str, Path(max_length=64)]


@router.get("", response_model=Page[RetirementChoiceView], operation_id="listRetirementChoices")
def list_retirement_choices(
    services: ServicesDep, principal: PrincipalDep, page: PageDep
) -> Page[RetirementChoiceView]:
    """Your open questions about the positions of strategies that stopped.
    The positions are held until you answer."""
    return page_of(services.retirement_choices.list_open(principal), page)


@router.post(
    "/{choice_id}/answer",
    response_model=RetirementChoiceView,
    operation_id="answerRetirementChoice",
    dependencies=needs(Permission.PORTFOLIO_TRADE),
)
def answer_retirement_choice(
    choice_id: ChoiceId,
    body: RetirementChoiceAnswer,
    services: ServicesDep,
    principal: PrincipalDep,
) -> RetirementChoiceView:
    """``exit`` sells the positions at the next run; ``keep`` holds them.
    One answer per question; it is logged."""
    return services.retirement_choices.answer(principal, choice_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
