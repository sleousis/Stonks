"""May you buy it with real money? One shared check for every place you pick
an instrument or a strategy (REQ-LEAD-COST-5)."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stonks.api.deps import PrincipalDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.buyable import MAX_TICKERS, BuyableView

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/buyable",
    tags=["plans"],
    responses=PROBLEM_RESPONSES,
)


@router.get("", response_model=BuyableView, operation_id="checkBuyable")
def check_buyable(
    services: ServicesDep,
    principal: PrincipalDep,
    tickers: Annotated[list[str] | None, Query(max_length=MAX_TICKERS)] = None,
    strategy_id: Annotated[str | None, Query(max_length=64)] = None,
    portfolio_id: Annotated[str | None, Query(max_length=64)] = None,
) -> BuyableView:
    """Whether your account may buy the `tickers`, or every instrument a
    strategy can choose, with real money: up to 5 names with the reason. It
    asks the rules of `portfolio_id`, or of your oldest portfolio that says
    where your account is. `checked` is false when none does."""
    return services.buyable.check(
        principal, tickers=tickers or (), strategy_id=strategy_id, portfolio_id=portfolio_id
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
