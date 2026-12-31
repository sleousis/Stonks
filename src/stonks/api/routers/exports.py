"""CSV downloads (roadmap 13.12). Each route answers ``text/csv`` as an
attachment. Portfolio files are about one of your portfolios (404
otherwise); lab trials need ``lab.run``; universe files are about one you
may see (404 otherwise). A person runs at most ``[api]
exports_at_once_per_person`` at once (429 over it)."""

from __future__ import annotations

from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response

from stonks.api.deps import PortfolioIdDep, PrincipalDep, ServicesDep, busy_slot, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.period_query import BenchmarkQuery, PeriodQuery
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.exports import CsvExport, ExportKind, ExportService, filename
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/exports",
    tags=["exports"],
    responses=PROBLEM_RESPONSES,
    # Each download holds one of the person's export slots (REQ-BOOKS-LIM-2).
    dependencies=[busy_slot("export")],
)

UniverseQuery = Annotated[str, Query(max_length=64, description="the universe's id")]

_CSV: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "A CSV file with a header row",
        "content": {"text/csv": {"schema": {"type": "string", "format": "binary"}}},
    }
}


def _service(services: ServicesDep) -> ExportService:
    return ExportService(services.context, services.portfolio)


def _csv(export: CsvExport, kind: ExportKind, scope: str) -> Response:
    """The file as an attachment. A file the row cap cut says so in its
    name and in ``X-Export-Cut`` (the rows it kept, the newest) and ``X-Export-Range`` (first
    and last day held, ``YYYY-MM-DD/YYYY-MM-DD``) for the console to show."""
    headers = {
        "Content-Disposition": f'attachment; filename="{filename(kind, scope, cut=export.cut)}"',
        "Cache-Control": "no-store",
    }
    if export.cut is not None:
        first, last = export.cut
        headers["X-Export-Cut"] = str(export.rows)
        headers["X-Export-Range"] = f"{first.isoformat()}/{last.isoformat()}"
    return Response(
        content=export.body.encode("utf-8"), media_type="text/csv; charset=utf-8", headers=headers
    )


@router.get(
    "/orders",
    operation_id="exportOrders",
    response_class=Response,
    responses=_CSV,
    summary="Orders as CSV",
)
def export_orders(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """Every order of one of your portfolios, newest first."""
    return _csv(_service(services).orders(portfolio_id), "orders", portfolio_id)


@router.get(
    "/fills",
    operation_id="exportFills",
    response_class=Response,
    responses=_CSV,
    summary="Fills as CSV",
)
def export_fills(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """Every fill of one of your portfolios, newest first."""
    return _csv(_service(services).fills(portfolio_id), "fills", portfolio_id)


@router.get(
    "/journal",
    operation_id="exportJournal",
    response_class=Response,
    responses=_CSV,
    summary="Trade journal as CSV",
)
def export_journal(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """The trade journal: each order with its reason, costs and your notes."""
    return _csv(_service(services).journal(portfolio_id), "journal", portfolio_id)


@router.get(
    "/round-trips",
    operation_id="exportRoundTrips",
    response_class=Response,
    responses=_CSV,
    summary="Journal round trips as CSV",
)
def export_round_trips(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """Every leg of your journal trades: entry, exit, P&L, R, excursions,
    exit trigger and your review, open trades first."""
    return _csv(_service(services).round_trips(portfolio_id), "round-trips", portfolio_id)


@router.get(
    "/snapshots",
    operation_id="exportSnapshots",
    response_class=Response,
    responses=_CSV,
    summary="Portfolio snapshots as CSV",
)
def export_snapshots(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """Every stored snapshot: cash, total value and positions, newest first."""
    return _csv(_service(services).snapshots(portfolio_id), "snapshots", portfolio_id)


@router.get(
    "/pnl",
    operation_id="exportPnl",
    response_class=Response,
    responses=_CSV,
    summary="Daily P&L as CSV",
)
def export_pnl(
    services: ServicesDep, portfolio_id: PortfolioIdDep, since: date | None = None
) -> Response:
    """Daily value, change in value and drawdown, oldest first, in the
    portfolio's base currency, and the TWR from the first row to each row
    with the dates it covers."""
    return _csv(_service(services).pnl(portfolio_id, since=since), "pnl", portfolio_id)


@router.get(
    "/period-report",
    operation_id="exportPeriodReport",
    response_class=Response,
    responses=_CSV,
    summary="Period report as CSV",
)
def export_period_report(
    services: ServicesDep,
    portfolio_id: PortfolioIdDep,
    period: PeriodQuery,
    benchmark: BenchmarkQuery = None,
) -> Response:
    """One month, quarter or year of one portfolio: a row per figure with its
    unit and the dates it covers (TWR, MWR, the benchmark, net flows,
    realised and unrealised P&L, fees, dividends, largest drawdown)."""
    body = _service(services).period_report(portfolio_id, period, benchmark)
    return _csv(body, "period-report", f"{portfolio_id}-{period}")


@router.get(
    "/positions",
    operation_id="exportPositions",
    response_class=Response,
    responses=_CSV,
    summary="Positions as CSV",
)
def export_positions(services: ServicesDep, portfolio_id: PortfolioIdDep) -> Response:
    """What one of your portfolios holds now, at the latest close, with a
    last row for its cash."""
    return _csv(_service(services).positions(portfolio_id), "positions", portfolio_id)


@router.get(
    "/cash-flows",
    operation_id="exportCashFlows",
    response_class=Response,
    responses=_CSV,
    summary="Deposits and withdrawals as CSV",
)
def export_cash_flows(
    services: ServicesDep, principal: PrincipalDep, portfolio_id: PortfolioIdDep
) -> Response:
    """Every deposit and withdrawal of one of your portfolios, oldest first,
    with the rate used when one was in another currency."""
    body = _service(services).cash_flows(principal, portfolio_id)
    return _csv(body, "cash-flows", portfolio_id)


@router.get(
    "/lab-trials",
    operation_id="exportLabTrials",
    response_class=Response,
    responses=_CSV,
    summary="Lab trial results as CSV",
    dependencies=needs(Permission.LAB_RUN),
)
def export_lab_trials(
    services: ServicesDep,
    principal: PrincipalDep,
    run_id: Annotated[
        str | None, Query(max_length=100, description="one lab run; default every run")
    ] = None,
) -> Response:
    """Every tuning trial of the recorded lab runs: parameters, score and
    status, newest run first."""
    export = _service(services).lab_trials(principal, run_id)
    return _csv(export, "lab-trials", run_id or "all")


@router.get(
    "/universe-members",
    operation_id="exportUniverseMembers",
    response_class=Response,
    responses=_CSV,
    summary="A universe's members on a date as CSV",
)
def export_universe_members(
    services: ServicesDep,
    principal: PrincipalDep,
    universe_id: UniverseQuery,
    as_of: date | None = None,
) -> Response:
    """The members of a universe on ``as_of`` (default today in UTC), point
    in time, with their names and exchanges."""
    export, day = _service(services).universe_members(
        principal, services.universes, universe_id, as_of
    )
    return _csv(export, "universe-members", f"{universe_id}-on-{day.isoformat()}")


@router.get(
    "/universe-history",
    operation_id="exportUniverseHistory",
    response_class=Response,
    responses=_CSV,
    summary="A universe's membership spans as CSV",
)
def export_universe_history(
    services: ServicesDep, principal: PrincipalDep, universe_id: UniverseQuery
) -> Response:
    """Who joined and left the universe, when, latest change first."""
    export = _service(services).universe_history(principal, services.universes, universe_id)
    return _csv(export, "universe-history", universe_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
