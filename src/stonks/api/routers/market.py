from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query

from stonks.api.deps import PageDep, PrincipalDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.indices import IndexMembersView, IndexView
from stonks.app.instrument import InstrumentOverview
from stonks.app.market import (
    DEFAULT_BAR_LIMIT,
    MAX_BAR_LIMIT,
    BarSeries,
    BreadthView,
    CoverageRow,
    CoverageSort,
    DataCoverage,
    Freshness,
    InstrumentView,
    ListingView,
)
from stonks.app.pagination import Page
from stonks.auth import Permission
from stonks.core.types import AssetClass

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/market",
    tags=["market"],
    responses=PROBLEM_RESPONSES,
)


@router.get("/instruments", response_model=Page[InstrumentView], operation_id="listInstruments")
def list_instruments(
    services: ServicesDep,
    page: PageDep,
    q: Annotated[str | None, Query(max_length=100, description="id or name substring")] = None,
    asset_class: AssetClass | None = None,
    include_delisted: Annotated[
        bool, Query(description="Also return delisted instruments (after listed ones).")
    ] = False,
    exchange: Annotated[
        str | None, Query(max_length=32, description="Only this exchange code, e.g. US.")
    ] = None,
) -> Page[InstrumentView]:
    """Instruments by id or name, best match first: the exact id, then the
    code before the dot (``aapl`` finds ``AAPL.US``), an id prefix, a name
    word prefix, then any substring. Delisted names are left out unless
    ``include_delisted``."""
    return services.market.instruments(
        q=q,
        asset_class=asset_class,
        exchange=exchange,
        include_delisted=include_delisted,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/listings", response_model=Page[ListingView], operation_id="listListings")
def list_listings(
    services: ServicesDep,
    page: PageDep,
    as_of: Annotated[date, Query(description="The day to answer for.")],
    exchange: Annotated[
        str | None,
        Query(
            min_length=1,
            max_length=32,
            description="Only this venue (NYSE) or ticker exchange code (US).",
        ),
    ] = None,
) -> Page[ListingView]:
    """The instruments listed on a past day, by id. Names delisted since are
    included, names listed later are not. A name listed from an unknown day
    counts as listed, with ``listed_from`` null."""
    return services.market.listings(
        as_of=as_of, exchange=exchange, limit=page.limit, offset=page.offset
    )


@router.get(
    "/instruments/{ticker}",
    response_model=InstrumentOverview,
    operation_id="getInstrumentOverview",
)
def get_instrument_overview(
    ticker: Annotated[str, Path(max_length=40, description="instrument id, e.g. AAPL.US")],
    services: ServicesDep,
    principal: PrincipalDep,
) -> InstrumentOverview:
    """The instrument page next to the chart: profile, next earnings and
    ex-dividend dates, recent filings and news, the universes it is a
    member of today and your screens that matched it (REQ-UNIV-MKT-9)."""
    return services.instrument.overview(principal, ticker)


@router.get("/indices", response_model=list[IndexView], operation_id="listIndices")
def list_indices(services: ServicesDep) -> list[IndexView]:
    """Indices to add tickers from: every index whose history is stored,
    with its member count today, then the indices a source can fetch
    (``stored`` false: reading their members uses vendor calls once)."""
    return services.indices.list()


_FETCH_RESPONSES: dict[int | str, dict[str, object]] = {
    403: {"model": ProblemDetails, "description": "Fetching the index needs lab.run"},
    502: {"model": ProblemDetails, "description": "The index source failed"},
}


@router.get(
    "/indices/{index_id}/members",
    response_model=IndexMembersView,
    operation_id="getIndexMembers",
    responses=_FETCH_RESPONSES,
)
def get_index_members(
    services: ServicesDep,
    principal: PrincipalDep,
    index_id: Annotated[str, Path(max_length=64, pattern=r"^[a-z0-9][a-z0-9_]{0,63}$")],
    as_of: Annotated[date | None, Query(description="Members on this day. Default: today.")] = None,
) -> IndexMembersView:
    """The index's members on a day, from the stored history. An index
    that is not stored yet is fetched from its source and stored first,
    which needs ``lab.run`` (403 otherwise, 502 when the source fails)."""
    return services.indices.members(index_id, principal, as_of=as_of)


@router.get("/bars", response_model=BarSeries, operation_id="getBars")
def get_bars(
    services: ServicesDep,
    ticker: str,
    interval: str = "1d",
    start: date | None = None,
    end: date | None = None,
    limit: Annotated[int, Query(ge=1, le=MAX_BAR_LIMIT)] = DEFAULT_BAR_LIMIT,
) -> BarSeries:
    """Bars in ``[start, end]``; the most recent ``limit`` when truncated."""
    return services.market.bars(ticker, interval=interval, start=start, end=end, limit=limit)


@router.get("/data-coverage", response_model=DataCoverage, operation_id="getDataCoverage")
def get_data_coverage(services: ServicesDep) -> DataCoverage:
    """Which kinds of data are stored at all: fundamentals, calendars, news
    and option chains (each needs a data plan that includes it)."""
    return services.market.data_coverage()


@router.get("/coverage", response_model=Page[CoverageRow], operation_id="listCoverage")
def list_coverage(
    services: ServicesDep,
    page: PageDep,
    ticker: str | None = None,
    interval: str | None = None,
    q: Annotated[str | None, Query(description="Part of the ticker, any case.")] = None,
    freshness: Annotated[
        Freshness | None, Query(description="Keep series by the age of their last bar.")
    ] = None,
    sort: Annotated[CoverageSort | None, Query(description="Sort the whole list.")] = None,
    dir: Literal["asc", "desc"] = "asc",
) -> Page[CoverageRow]:
    """First/last bar and row count per (ticker, interval), times in UTC.
    Filter by part of the ticker and by freshness; sort on any column."""
    return services.market.coverage(
        ticker=ticker,
        interval=interval,
        q=q,
        freshness=freshness,
        sort=sort,
        dir=dir,
        limit=page.limit,
        offset=page.offset,
    )


@router.get(
    "/breadth",
    response_model=BreadthView,
    operation_id="getMarketBreadth",
    dependencies=needs(Permission.READ),
)
def get_breadth(
    services: ServicesDep,
    as_of: Annotated[
        date | None, Query(description="Measure on this day. Default: the last day with bars.")
    ] = None,
) -> BreadthView:
    """How many stocks take part in the market's move: advances and
    declines, the share above the 50 and 200 day averages, new one year
    highs and lows, and distribution days on the index, with plain words.
    Display only. Answers within ``[breadth] wait_seconds``: the last known
    value with its age while a refresh runs, ``status: computing`` before
    the first value, ``failed`` with the reason (P49)."""
    return services.market.breadth(as_of=as_of)
