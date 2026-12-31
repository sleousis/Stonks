from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query, Response
from pydantic import BeforeValidator

from stonks.api.deps import (
    OptionalPrincipalDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    require_permission,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.api.slow_reads import bounded
from stonks.app.leaderboard import (
    LeaderboardService,
    LeaderboardView,
    SortKey,
    TearSheetView,
    current_sort,
)
from stonks.app.library import LibraryAuthor, LibraryService, LibraryView
from stonks.app.newer_versions import NewerVersions, OlderVersionRequest, StrategyVersions
from stonks.app.pagination import Page, page_of
from stonks.app.strategies import (
    ReviewRequest,
    StatusChangeRequest,
    StatusChangeView,
    StrategyDetail,
    StrategyReportRequest,
    StrategyReportView,
    StrategyStatus,
    StrategyStatusCounts,
    StrategySummary,
)
from stonks.app.strategy_exports import HistoryFormat, StrategyExportService
from stonks.auth import Permission, Principal
from stonks.core.types import AssetClass
from stonks.production.evidence_level import EvidenceKey
from stonks.strategies.base import AlphaFamily, TradingRhythm

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/strategies",
    tags=["strategies"],
    responses=PROBLEM_RESPONSES,
)

#: Optional body: the routes answer 409 (promotion refused by the go-live
#: gate) or 422 (missing reason, short override reason) without one.
StatusBody = StatusChangeRequest
#: Demote, retire, review. The service also asks for the strategy's author
#: or an admin, because these can change other people's trading.
_promote = [Depends(require_permission(Permission.STRATEGY_PROMOTE))]
#: Any trader may approve. It opens the way to real money, so it takes a
#: fresh second factor on the server: API tokens get 403 ``step_up_required``.
_go_live = [Depends(require_permission(Permission.STRATEGY_GO_LIVE))]
#: The export files name who approved and reviewed what: admins only.
_records = [Depends(require_permission(Permission.AUDIT_READ))]

_FILE = {"schema": {"type": "string", "format": "binary"}}


def _file(body: str, name: str, fmt: HistoryFormat) -> Response:
    safe = "".join(c if c.isalnum() or c in "-_" else "-" for c in name)[:80]
    day = datetime.now(UTC).date().isoformat()
    media = "text/csv; charset=utf-8" if fmt == "csv" else "application/json"
    return Response(
        content=body.encode("utf-8"),
        media_type=media,
        headers={
            "Content-Disposition": f'attachment; filename="stonks-{safe}-{day}.{fmt}"',
            "Cache-Control": "no-store",
        },
    )


_CSV: dict[int | str, dict[str, Any]] = {
    200: {"description": "A CSV file with a header row", "content": {"text/csv": _FILE}}
}
_CSV_OR_JSON: dict[int | str, dict[str, Any]] = {
    200: {
        "description": "The history as a file",
        "content": {"text/csv": _FILE, "application/json": _FILE},
    }
}


@router.get("", response_model=Page[StrategySummary], operation_id="listStrategies")
def list_strategies(
    services: ServicesDep,
    page: PageDep,
    principal: OptionalPrincipalDep,
    status: StrategyStatus | None = None,
    q: Annotated[
        str | None,
        Query(max_length=200, description="case-insensitive substring of the id or class path"),
    ] = None,
    created_by: Annotated[
        str | None,
        Query(
            max_length=100,
            description="only strategies your user id, member (other people), lab, studio, "
            "starter or system made. An admin may give any user id",
        ),
    ] = None,
) -> Page[StrategySummary]:
    return services.strategies.list(
        status=status,
        q=q,
        created_by=created_by,
        limit=page.limit,
        offset=page.offset,
        principal=principal,
    )


@router.get("/summary", response_model=StrategyStatusCounts, operation_id="getStrategySummary")
def strategy_summary(services: ServicesDep, response: Response) -> StrategyStatusCounts:
    """Registered strategies counted by lifecycle status, in one call."""
    return bounded(
        services,
        response,
        "strategy-summary",
        services.strategies.counts,
        what="the strategy summary",
    )


@router.get("/library", response_model=LibraryView, operation_id="getStrategyLibrary")
def get_strategy_library(
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    q: Annotated[
        str | None, Query(max_length=200, description="words of a name, a ticker or an idea")
    ] = None,
    family: Annotated[AlphaFamily | None, Query(description="the family of ideas")] = None,
    asset_class: Annotated[AssetClass | None, Query(description="what it trades")] = None,
    rhythm: Annotated[TradingRhythm | None, Query(description="how often it decides")] = None,
    author: Annotated[
        LibraryAuthor | None,
        Query(description="you, member (somebody else here), stonks or unknown"),
    ] = None,
    level: Annotated[EvidenceKey | None, Query(description="one evidence level")] = None,
) -> LibraryView:
    """Every strategy put on trial here, stopped ones included, and the
    built-in ideas, by evidence level, then days held up on paper, then name.
    There is no other order. An entry says how far the strategy got and never
    who follows it, in which portfolio or with what money."""
    return LibraryService(services.context).library(
        q=q,
        family=family,
        asset_class=asset_class,
        rhythm=rhythm,
        author=author,
        level=level,
        principal=principal,
    )


@router.get("/leaderboard", response_model=LeaderboardView, operation_id="getLeaderboard")
def get_leaderboard(
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    sort: Annotated[
        SortKey,
        BeforeValidator(current_sort),
        Query(description="rank by verdict, worst drawdown or trades"),
    ] = "verdict",
    include_retired: Annotated[bool, Query(description="also list stopped strategies")] = False,
) -> LeaderboardView:
    """Every strategy ranked by its verdict, never by return alone: its paper
    result (the model book the tick keeps for it), trade counts, survival
    tests passed and the go-live verdict. ``figures`` says how to read the
    result: its source and period, whether it is too early or old, and the
    lab trials behind it. One strategy that cannot be read is marked
    ``unavailable`` and the others still show."""
    board = LeaderboardService(services.context, services.strategies)
    return board.leaderboard(sort=sort, include_retired=include_retired, principal=principal)


@router.get(
    "/inventory/export",
    operation_id="exportStrategyInventory",
    response_class=Response,
    responses=_CSV,
    summary="Strategy inventory as CSV",
    dependencies=_records,
)
def export_inventory(services: ServicesDep, principal: PrincipalDep) -> Response:
    """Every registered strategy, one row each: name, class, status, tier,
    creator, approval, reviews and the current model version. Admins only."""
    body = StrategyExportService(services.context).inventory(principal)
    return _file(body, "strategy-inventory", "csv")


@router.get("/{strategy_id}", response_model=StrategyDetail, operation_id="getStrategy")
def get_strategy(
    strategy_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> StrategyDetail:
    return services.strategies.get(strategy_id, principal)


@router.get(
    "/{strategy_id}/history",
    response_model=Page[StatusChangeView],
    operation_id="getStrategyHistory",
)
def get_strategy_history(
    strategy_id: str, services: ServicesDep, page: PageDep
) -> Page[StatusChangeView]:
    """The strategy's audited status changes and interventions, oldest first."""
    return page_of(services.strategies.history(strategy_id), page)


@router.get(
    "/{strategy_id}/history/export",
    operation_id="exportStrategyHistory",
    response_class=Response,
    responses=_CSV_OR_JSON,
    summary="A strategy's full history as a file",
    dependencies=_records,
)
def export_history(
    strategy_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    fmt: Annotated[HistoryFormat, Query(alias="format", description="csv or json")] = "csv",
) -> Response:
    """Status changes, interventions, reviews and model version events of one
    strategy, oldest first. JSON also holds the check reports. Admins only."""
    body = StrategyExportService(services.context).history(principal, strategy_id, fmt)
    return _file(body, f"strategy-history-{strategy_id}", fmt)


@router.get("/{strategy_id}/tearsheet", response_model=TearSheetView, operation_id="getTearSheet")
def get_tear_sheet(
    strategy_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> TearSheetView:
    """One strategy on one page: paper figures and value curve, monthly
    returns, recent model-book trades, survival verdicts, the go-live report
    and the status history. Stored data only; backtests run in the lab."""
    board = LeaderboardService(services.context, services.strategies)
    return board.tear_sheet(strategy_id, principal)


def _change(
    services,
    principal: Principal,
    strategy_id: str,
    status: StrategyStatus,
    body: StatusChangeRequest,
):
    """The audit actor is the caller (``user:<id>``); ``body.actor`` is
    accepted for old clients and ignored."""
    return services.strategies.set_status(
        strategy_id,
        status,
        actor=principal.actor,
        reason=body.reason,
        override=body.override if status == "active" else False,
        principal=principal,
    )


@router.post(
    "/{strategy_id}/promote",
    response_model=StrategyDetail,
    operation_id="promoteStrategy",
    dependencies=_go_live,
)
def promote(
    strategy_id: str, services: ServicesDep, principal: PrincipalDep, body: StatusBody
) -> StrategyDetail:
    """Move to ``active``. Any trader may: it starts and changes nobody
    else's trading, and the default portfolio follows only when its own
    owner approves. Needs a passing go-live check (409 with the failing
    checks otherwise), or ``override`` with a ``reason`` of at least 20
    characters (422 when shorter). A stopped strategy other people still
    follow is refused (409). Needs a second factor from the last few minutes
    (step-up), so API tokens get 403."""
    return _change(services, principal, strategy_id, "active", body)


@router.post(
    "/{strategy_id}/retire",
    response_model=StrategyDetail,
    operation_id="retireStrategy",
    dependencies=_promote,
)
def retire(
    strategy_id: str, services: ServicesDep, principal: PrincipalDep, body: StatusBody
) -> StrategyDetail:
    """Move to ``retired``: its author or an admin. Needs a ``reason`` (422
    without one)."""
    return _change(services, principal, strategy_id, "retired", body)


@router.post(
    "/{strategy_id}/shadow",
    response_model=StrategyDetail,
    operation_id="shadowStrategy",
    dependencies=_promote,
)
def shadow(
    strategy_id: str, services: ServicesDep, principal: PrincipalDep, body: StatusBody
) -> StrategyDetail:
    """Move to ``shadow``: its author or an admin. Needs a ``reason`` (422
    without one)."""
    return _change(services, principal, strategy_id, "shadow", body)


@router.post(
    "/{strategy_id}/review",
    response_model=StrategyDetail,
    operation_id="markStrategyReviewed",
    dependencies=_promote,
)
def mark_reviewed(
    strategy_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: Annotated[ReviewRequest | None, Body()] = None,
) -> StrategyDetail:
    """Record the periodic review of an approved strategy by its author or
    an admin (REQ-STRAT-MON-4): the next review is due after the days of its
    materiality tier (``[registry] review_every_days*``), from today. 409
    for a strategy that is not approved. The ``outcome`` (passed, watch,
    retire) is logged as an intervention, and ``retire`` also retires it
    (REQ-STRAT-MON-5). 422 for watch or retire without a reason in ``notes``."""
    request = body if body is not None else ReviewRequest()
    return services.strategies.mark_reviewed(
        strategy_id,
        actor=principal.actor,
        notes=request.notes,
        outcome=request.outcome,
        principal=principal,
    )


@router.post(
    "/{strategy_id}/report",
    response_model=StrategyReportView,
    operation_id="reportStrategy",
    status_code=202,
    dependencies=[Depends(require_permission(Permission.READ))],
)
def report_strategy(
    strategy_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    body: StrategyReportRequest,
) -> StrategyReportView:
    """Report a registered strategy to the admins (REQ-STRAT-SEC-10): its
    name or description is abusive, misleading or not what it says. Anyone
    signed in may, viewers too. The report is in the audit trail and the
    admins get an alert. Nothing about the strategy changes."""
    return services.strategies.report(strategy_id, principal=principal, reason=body.reason)


#: The author links what they put on trial. The service asks for the author or an admin.
_trial = [Depends(require_permission(Permission.STRATEGY_TRIAL))]


@router.get(
    "/{strategy_id}/version-links",
    response_model=StrategyVersions,
    operation_id="getStrategyVersionLinks",
)
def get_version_links(
    strategy_id: str, services: ServicesDep, principal: OptionalPrincipalDep = None
) -> StrategyVersions:
    """The strategy this one is a newer version of, and its own newest version
    (REQ-LEAD-LIB-7). Its author also gets the strategies it can be linked to."""
    return NewerVersions(services.context).line(principal, strategy_id)


@router.put(
    "/{strategy_id}/version-links",
    response_model=StrategyVersions,
    operation_id="linkOlderVersion",
    dependencies=_trial,
)
def link_older_version(
    strategy_id: str, body: OlderVersionRequest, services: ServicesDep, principal: PrincipalDep
) -> StrategyVersions:
    """Say that this strategy is a newer version of another one by the same
    author, put on trial before it. Its followers are told once and read what
    changed. Nobody is moved."""
    return NewerVersions(services.context).link(principal, strategy_id, body.strategy_id)


@router.delete(
    "/{strategy_id}/version-links",
    response_model=StrategyVersions,
    operation_id="unlinkOlderVersion",
    dependencies=_trial,
)
def unlink_older_version(
    strategy_id: str, services: ServicesDep, principal: PrincipalDep
) -> StrategyVersions:
    """Take the link to the older version back. Follows that moved stay."""
    return NewerVersions(services.context).unlink(principal, strategy_id)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
