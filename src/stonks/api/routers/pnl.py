from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Query

from stonks.api.deps import PortfolioIdDep, ServicesDep
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.operations import PnlSeries, PnlView

router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/pnl", tags=["pnl"], responses=PROBLEM_RESPONSES
)


@router.get("", response_model=PnlSeries, operation_id="getPnl")
def get_pnl(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    since: date | None = None,
    view: Annotated[
        PnlView,
        Query(
            description="``overview``: the same figures with the last three months of ``rows``"
            " only, and without ``base_rows``."
        ),
    ] = "full",
) -> PnlSeries:
    """Daily P&L of one of your portfolios (last snapshot per UTC day).
    Returns and drawdown are measured from inception even when ``since``
    trims it."""
    return services.operations.pnl(since=since, portfolio_id=portfolio_id, view=view)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
