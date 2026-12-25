from __future__ import annotations

from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from stonks.api.deps import (
    OptionalPrincipalDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    require_permission,
)
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.etag import PreconditionsDep
from stonks.api.mounts import Mount
from stonks.api.routers._jobs_common import JOB_CREATED, accepted
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.errors import NotFoundError
from stonks.app.jobs import Job
from stonks.app.pagination import Page, page_of
from stonks.app.universes import (
    UNIVERSE_ENSURE_JOB,
    UNIVERSE_REFRESH_JOB,
    EnsureDataRequest,
    ExchangeView,
    IndexHistoryImport,
    IndexHistoryView,
    MembershipSpanView,
    UniverseCoverage,
    UniverseCreate,
    UniverseMembers,
    UniverseRefreshView,
    UniverseSharing,
    UniverseUpdate,
    UniverseView,
)
from stonks.auth import Permission, require
from stonks.auth.principal import Principal
from stonks.ingest.ensure import EnsureReport

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/universes",
    tags=["universes"],
    responses=PROBLEM_RESPONSES,
)

#: Creating, refreshing and filling universes is research work.
_lab = [Depends(require_permission(Permission.LAB_RUN))]
#: Deleting one takes its members from every lab run that names it: admins only.
_admin = [Depends(require_permission(Permission.UNIVERSE_ADMIN))]


def _trading_universe(services: ServicesDep) -> str | None:
    """The stored universe the production tick trades, if it names one."""
    universe = services.context.settings.production.universe
    return universe if isinstance(universe, str) else None


def guard_trading_universe(services: ServicesDep, principal: Principal, universe_id: str) -> None:
    """The trading universe decides what every book buys. Changing it is an
    admin setting, so changing its definition is admin work too."""
    if universe_id == _trading_universe(services):
        require(principal, Permission.UNIVERSE_ADMIN)


def _guard_trading_index(services: ServicesDep, principal: Principal, index_id: str) -> bool:
    """An index universe follows the constituents imported for its index.
    True when the trading universe follows ``index_id``."""
    trading = _trading_universe(services)
    if trading is None:
        return False
    try:
        definition = services.universes.get(trading)
    except NotFoundError:
        return False
    if definition.kind == "index" and definition.spec.get("index_id") == index_id:
        require(principal, Permission.UNIVERSE_ADMIN)
        return True
    return False


@router.get("", response_model=Page[UniverseView], operation_id="listUniverses")
def list_universes(
    services: ServicesDep, page: PageDep, principal: OptionalPrincipalDep
) -> Page[UniverseView]:
    """The stored universes you may see, by id: yours, the ones shared with
    everyone, and the ones the daily tick, an active strategy or a
    subscription uses (REQ-UNIV-SET-23)."""
    return page_of(services.universes.list(principal), page)


@router.post(
    "",
    response_model=UniverseView,
    status_code=201,
    operation_id="createUniverse",
    dependencies=_lab,
)
def create_universe(
    body: UniverseCreate, services: ServicesDep, principal: PrincipalDep
) -> UniverseView:
    """Store a universe definition (409 when the id exists). It has no
    members until its first refresh. It is private to you until you share it."""
    guard_trading_universe(services, principal, body.id)
    return services.universes.create(body, principal)


@router.post(
    "/index-history",
    response_model=IndexHistoryView,
    operation_id="importIndexHistory",
    dependencies=_lab,
)
def import_index_history(
    body: IndexHistoryImport, services: ServicesDep, principal: PrincipalDep
) -> IndexHistoryView:
    """Import an index's constituents and changes (CSV or JSON) for
    ``index`` universes to rebuild membership from. A date after today is
    refused. An index other people rely on (one a source offers, one
    someone else imported first or one another person's universe follows)
    needs ``universe.admin``. The index the trading universe follows needs
    a reason too."""
    trading = _guard_trading_index(services, principal, body.index_id)
    return services.universes.import_index_history(body, principal, trading=trading)


@router.delete(
    "/index-history/{index_id}/{day}",
    response_model=IndexHistoryView,
    operation_id="deleteIndexHistoryDay",
    dependencies=_admin,
)
def delete_index_history_day(
    index_id: str,
    day: date,
    services: ServicesDep,
    principal: PrincipalDep,
    reason: Annotated[
        str | None, Query(max_length=500, description="why; kept in the audit log")
    ] = None,
) -> IndexHistoryView:
    """Remove the snapshot and the changes an index history holds for
    ``day``, and return what is left (404 when that day holds nothing).
    Admins only, with a reason."""
    return services.universes.delete_index_day(index_id, day, principal, reason=reason)


@router.get("/exchanges", response_model=Page[ExchangeView], operation_id="listUniverseExchanges")
def list_exchanges(services: ServicesDep, page: PageDep) -> Page[ExchangeView]:
    """Exchanges our instruments name, with counts, for picking an
    ``exchange`` universe. A source may list more than we hold."""
    return page_of(services.universes.exchanges(), page)


@router.get(
    "/refresh/{job_id}/result",
    response_model=UniverseRefreshView,
    operation_id="getUniverseRefreshResult",
)
def get_refresh_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> UniverseRefreshView:
    """The result of a succeeded refresh job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, UNIVERSE_REFRESH_JOB, UniverseRefreshView, principal)


@router.get(
    "/ensure/{job_id}/result", response_model=EnsureReport, operation_id="getUniverseEnsureResult"
)
def get_ensure_result(
    job_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> EnsureReport:
    """The result of a succeeded ensure-data job (409 until it has succeeded)."""
    return services.jobs.typed_result(job_id, UNIVERSE_ENSURE_JOB, EnsureReport, principal)


@router.get("/{universe_id}", response_model=UniverseView, operation_id="getUniverse")
def get_universe(
    universe_id: str, services: ServicesDep, principal: OptionalPrincipalDep, tags: PreconditionsDep
) -> UniverseView:
    """One universe, with its ``ETag`` for ``If-Match`` on a change (REQ-API-WRITE-3)."""
    return tags.tag(services.universes.get(universe_id, principal))


@router.put(
    "/{universe_id}/sharing",
    response_model=UniverseView,
    operation_id="shareUniverse",
    dependencies=_lab,
)
def share_universe(
    universe_id: str,
    body: UniverseSharing,
    services: ServicesDep,
    principal: PrincipalDep,
    tags: PreconditionsDep,
) -> UniverseView:
    """Share the universe with everyone, read only, or make it private
    again (Owner UNIV1). Only its owner or an admin. 412 when ``If-Match``
    names an older version."""
    tags.check(lambda: services.universes.get(universe_id, principal))
    return tags.tag(services.universes.set_shared(principal, universe_id, body))


@router.put(
    "/{universe_id}",
    response_model=UniverseView,
    operation_id="updateUniverse",
    dependencies=_lab,
)
def update_universe(
    universe_id: str,
    body: UniverseUpdate,
    services: ServicesDep,
    principal: PrincipalDep,
    tags: PreconditionsDep,
) -> UniverseView:
    """Replace the definition. The members stay as they are until the next
    refresh. Only its owner or an admin. The trading universe
    (``[production].universe``) needs ``universe.admin`` and a reason. 412
    when ``If-Match`` names an older version."""
    guard_trading_universe(services, principal, universe_id)
    tags.check(lambda: services.universes.get(universe_id, principal))
    return tags.tag(services.universes.update(universe_id, body, principal))


@router.delete(
    "/{universe_id}",
    status_code=204,
    response_class=Response,
    operation_id="deleteUniverse",
    dependencies=_admin,
)
def delete_universe(
    universe_id: str,
    services: ServicesDep,
    principal: PrincipalDep,
    reason: Annotated[
        str | None, Query(max_length=500, description="why; kept in the audit log")
    ] = None,
) -> Response:
    """Delete the definition and its membership rows (204, then 404 for a
    second delete). 409 ``universe_in_use`` with ``used_by`` while the daily
    tick, a registered strategy, a rule universe or a screen alert names it."""
    services.universes.delete(universe_id, principal, reason=reason)
    return Response(status_code=204)


@router.get(
    "/{universe_id}/members", response_model=UniverseMembers, operation_id="getUniverseMembers"
)
def get_members(
    universe_id: str,
    services: ServicesDep,
    principal: OptionalPrincipalDep,
    as_of: date | None = None,
) -> UniverseMembers:
    """Members on ``as_of``, point in time. Without it, today's date in UTC,
    and ``as_of_default`` says so (REQ-UNIV-SET-14)."""
    return services.universes.members(universe_id, as_of, principal)


@router.get(
    "/{universe_id}/coverage",
    response_model=UniverseCoverage,
    operation_id="getUniverseCoverage",
)
def get_coverage(
    universe_id: str, services: ServicesDep, principal: OptionalPrincipalDep
) -> UniverseCoverage:
    """Members per year (on 30 June, and today) against today's count, with a warning
    when the history thins out going back (REQ-UNIV-SET-20)."""
    return services.universes.coverage(universe_id, principal)


@router.get(
    "/{universe_id}/history",
    response_model=Page[MembershipSpanView],
    operation_id="getUniverseHistory",
)
def get_history(
    universe_id: str,
    services: ServicesDep,
    page: PageDep,
    principal: OptionalPrincipalDep,
    ticker: Annotated[
        str | None, Query(max_length=64, description="tickers containing this")
    ] = None,
) -> Page[MembershipSpanView]:
    """Membership spans, latest change first: who joined and left, when."""
    return services.universes.history(
        universe_id, ticker=ticker, limit=page.limit, offset=page.offset, principal=principal
    )


@router.post(
    "/{universe_id}/refresh", **JOB_CREATED, operation_id="refreshUniverse", dependencies=_lab
)
def refresh_universe(
    universe_id: str, services: ServicesDep, principal: PrincipalDep, response: Response
) -> Job:
    """Queue a refresh that rebuilds the universe's membership; poll
    ``/api/jobs/{id}`` or stream its events."""
    return accepted(
        services.universes.submit_refresh(
            universe_id, owner_id=principal.user_id, principal=principal
        ),
        response,
    )


@router.post(
    "/{universe_id}/ensure", **JOB_CREATED, operation_id="ensureUniverseData", dependencies=_lab
)
def ensure_data(
    universe_id: str,
    body: EnsureDataRequest,
    services: ServicesDep,
    principal: PrincipalDep,
    response: Response,
) -> Job:
    """Queue a job that fetches the missing bars of every member over the
    window, delisted names included."""
    return accepted(
        services.universes.submit_ensure(
            universe_id, body, owner_id=principal.user_id, principal=principal
        ),
        response,
    )


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
