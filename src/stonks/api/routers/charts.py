"""Price charts (roadmap 13.5): bars, your fills and the strategies'
signals of one ticker in one read, and several tickers compared on one
scale with drawdown and rolling Sharpe."""

from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Path, Query, Response

from stonks.api.deps import OptionalPrincipalDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.charts import (
    DEFAULT_CHART_BARS,
    DEFAULT_ROLLING_WINDOW,
    MAX_CHART_BARS,
    MAX_ROLLING_WINDOW,
    MIN_ROLLING_WINDOW,
    ChartService,
    ChartView,
    CompareView,
    ReturnLinesView,
)
from stonks.app.errors import NotFoundError
from stonks.app.forecast_fan import (
    DEFAULT_HORIZON,
    DEFAULT_MODEL,
    MAX_HORIZON,
    ForecastFanService,
    ForecastFanView,
    ForecastModelView,
)
from stonks.app.jobs import Job
from stonks.auth.policy import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/charts",
    tags=["charts"],
    responses=PROBLEM_RESPONSES,
)


# Declared before ``/{ticker}`` so "compare" is never read as a ticker.
@router.get("/compare", response_model=CompareView, operation_id="compareCharts")
def compare_charts(
    services: ServicesDep,
    tickers: Annotated[
        str,
        Query(
            min_length=1,
            max_length=400,
            description="comma-separated instrument ids, at most 6, e.g. AAPL.US,MSFT.US",
        ),
    ],
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_CHART_BARS)] = DEFAULT_CHART_BARS,
    window: Annotated[
        int,
        Query(
            ge=MIN_ROLLING_WINDOW,
            le=MAX_ROLLING_WINDOW,
            description="bars behind each rolling Sharpe point",
        ),
    ] = DEFAULT_ROLLING_WINDOW,
) -> CompareView:
    """Daily adjusted closes of up to six tickers rebased to 100 on the
    first day they all have a price, each with its drawdown from the
    running peak and its rolling Sharpe (annualized, 365 days for crypto).
    Tickers without prices are listed in ``missing``."""
    return ChartService(services.context).compare(
        tickers.split(","), start=start, end=end, limit=limit, window=window
    )


@router.get(
    "/returns",
    response_model=ReturnLinesView,
    operation_id="getReturnLines",
    dependencies=needs(Permission.READ),
)
def return_lines(
    services: ServicesDep,
    start: Annotated[date, Query(description="the first day of the chart the lines join")],
    end: Annotated[date, Query(description="its last day")],
    tickers: Annotated[
        str, Query(max_length=400, description="comma-separated instrument ids")
    ] = "",
    strategies: Annotated[
        str, Query(max_length=1000, description="comma-separated strategy ids")
    ] = "",
) -> ReturnLinesView:
    """Up to four tickers or strategies as growth of 1 over exactly the
    dates of a return chart: a ticker's adjusted price, a strategy's test
    book. One with no value on the first day is in ``missing`` with the
    reason."""
    return ChartService(services.context).returns(
        tickers.split(","), strategies.split(","), start=start, end=end
    )


@router.get(
    "/forecast-models",
    response_model=list[ForecastModelView],
    operation_id="listFanModels",
    dependencies=needs(Permission.LAB_RUN),
)
def list_fan_models(services: ServicesDep, principal: PrincipalDep) -> list[ForecastModelView]:
    """The models a ticker page can draw a forecast fan with (traders and
    admins only, REQ-ADV-FCAST-13)."""
    return ForecastFanService(services.context).models(principal)


@router.get(
    "/{ticker}/forecast",
    response_model=ForecastFanView,
    operation_id="getForecastFan",
    dependencies=needs(Permission.LAB_RUN),
)
def get_forecast_fan(
    ticker: Annotated[str, Path(max_length=40, description="instrument id, e.g. AAPL.US")],
    services: ServicesDep,
    principal: PrincipalDep,
    model: Annotated[str, Query(max_length=40)] = DEFAULT_MODEL,
    horizon: Annotated[int, Query(ge=1, le=MAX_HORIZON)] = DEFAULT_HORIZON,
) -> ForecastFanView:
    """A model's quantile bands for the next ``horizon`` daily closes,
    labelled with the model, its cutoff and "research only". Traders and
    admins only; viewers get a 403 (Owner ADV7)."""
    return ForecastFanService(services.context).fan(principal, ticker, model=model, horizon=horizon)


@router.post(
    "/{ticker}/fetch",
    **JOB_CREATED,
    operation_id="fetchChartData",
    dependencies=needs(Permission.LAB_RUN),
)
def fetch_chart_data(
    ticker: Annotated[str, Path(max_length=40, description="instrument id, e.g. AAPL.US")],
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Queue a job that fetches the ticker's missing daily bars over about
    three years, delisted names included, for a chart that has none
    (REQ-UNIV-MKT-10). Traders and admins only (``lab.run``)."""
    return accepted(services.chart_fetch.submit(ticker, owner_id=principal.user_id), response)


@router.get("/{ticker}", response_model=ChartView, operation_id="getChart")
def get_chart(
    ticker: Annotated[str, Path(max_length=40, description="instrument id, e.g. AAPL.US")],
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    interval: str = "1d",
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_CHART_BARS)] = DEFAULT_CHART_BARS,
    portfolio_id: Annotated[
        str | None,
        Query(max_length=64, description="One of your portfolios (404 otherwise)."),
    ] = None,
    strategy_id: Annotated[
        str | None, Query(max_length=200, description="only this strategy's signals")
    ] = None,
) -> ChartView:
    """Bars of one ticker (the latest ``limit`` in the window), your fills
    of it in one of your portfolios (default your own book; none when you
    have no portfolio) and every strategy's signal events for it. The
    minutes of the live stream are there only for someone who may see its
    prices. Everyone else gets them after the close, from the vendor's final
    ones."""
    resolved: str | None = None
    if principal is not None:
        try:
            resolved = services.portfolio.resolve(principal, portfolio_id)
        except NotFoundError:
            if portfolio_id is not None:
                raise
    return ChartService(services.context).chart(
        ticker,
        portfolio_id=resolved,
        interval=interval,
        start=start,
        end=end,
        limit=limit,
        strategy_id=strategy_id,
        live=services.live_prices.sees_stream(principal),
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
