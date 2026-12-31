"""Broker connections (design section 6): the caller's links to brokers and
aggregators, synced into broker-kind portfolios.

Every route takes the caller's scope (:func:`~stonks.api.deps.current_scope`),
so each needs the bearer token, reads included, and another user's
connection id is a 404. The service writes the audit rows. Credentials only
ever travel in the body of ``POST /api/connections/keys``.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query

from stonks.api.deps import SHOWN_ONCE, PageDep, ScopeDep, ServicesDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.connections import (
    BrokerAccountView,
    ClaimGatewayRequest,
    ConfirmWithdrawalOffRequest,
    ConnectionView,
    ConnectWithKeysRequest,
    DisconnectView,
    IbkrGatewayChoice,
    LinkAccountRequest,
    LinkResultView,
    PortalLinkView,
    ProviderView,
    StartPortalRequest,
    SyncAllView,
    SyncResultView,
)
from stonks.app.pagination import Page, page_of
from stonks.auth import Permission

router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/connections",
    tags=["connections"],
    responses=PROBLEM_RESPONSES,
)


@router.get("/providers", response_model=list[ProviderView], operation_id="listProviders")
def list_providers(services: ServicesDep, scope: ScopeDep) -> list[ProviderView]:
    """Every provider. ``enabled`` marks the ones an admin turned on
    (``[connections].enabled_providers``) and configured: nothing else can
    be connected. ``has_paper`` marks providers with paper accounts."""
    return services.connections.providers(scope)


@router.get("", response_model=Page[ConnectionView], operation_id="listConnections")
def list_connections(services: ServicesDep, scope: ScopeDep, page: PageDep) -> Page[ConnectionView]:
    """The caller's connections, oldest first."""
    return page_of(services.connections.list(scope), page)


@router.post(
    "/keys",
    status_code=201,
    response_model=ConnectionView,
    operation_id="connectWithKeys",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def connect_with_keys(
    body: ConnectWithKeysRequest, services: ServicesDep, scope: ScopeDep
) -> ConnectionView:
    """Connect with API keys. The keys are checked against the provider
    first (refused keys are never stored), then sealed at rest; they are
    never returned or logged. New accounts get a broker portfolio each."""
    return services.connections.connect_with_keys(scope, body)


@router.post(
    "/portal",
    status_code=201,
    response_model=PortalLinkView,
    operation_id="startConnectionPortal",
    dependencies=[*needs(Permission.CONNECTION_MANAGE), SHOWN_ONCE],
)
def start_portal(
    body: StartPortalRequest, services: ServicesDep, scope: ScopeDep
) -> PortalLinkView:
    """Start a hosted-login connection: returns the one-time provider URL.
    The provider redirects to ``redirect_uri`` with ``connection_id`` and
    ``state``; pass both to ``GET /api/connections/callback``."""
    return services.connections.start_portal(scope, body)


@router.get("/callback", response_model=ConnectionView, operation_id="completeConnectionPortal")
def complete_portal(
    services: ServicesDep,
    scope: ScopeDep,
    connection_id: Annotated[str, Query(min_length=1, max_length=64)],
    state: Annotated[str, Query(min_length=1, max_length=256)],
    status: Annotated[
        str | None, Query(max_length=64, description="the provider's outcome, if it sends one")
    ] = None,
) -> ConnectionView:
    """Finish a hosted-login connection: checks the one-time ``state`` and
    lists the accounts the user linked at the provider."""
    return services.connections.complete_portal(scope, connection_id, state, status)


@router.get(
    "/gateways", response_model=list[IbkrGatewayChoice], operation_id="listConnectionGateways"
)
def list_gateways(services: ServicesDep, scope: ScopeDep) -> list[IbkrGatewayChoice]:
    """The IB Gateways for a person's own IBKR login: yours, and the ones an
    admin prepared that are free to take. Another person's never shows."""
    return services.connections.gateways(scope)


@router.post(
    "/gateways",
    status_code=201,
    response_model=IbkrGatewayChoice,
    operation_id="claimConnectionGateway",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def claim_gateway(
    body: ClaimGatewayRequest, services: ServicesDep, scope: ScopeDep
) -> IbkrGatewayChoice:
    """Take a free gateway for your own IBKR account. It serves only your
    portfolios from then on. The IBKR login is typed on the server, never
    here. 409 when the gateway or the account is taken."""
    return services.connections.claim_gateway(scope, body)


@router.delete(
    "/gateways/{name}",
    status_code=204,
    operation_id="releaseConnectionGateway",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def release_gateway(name: str, services: ServicesDep, scope: ScopeDep) -> None:
    """Give up your own gateway. 409 while a portfolio still reads it. Nobody
    can take it again until an admin has cleared its login."""
    services.connections.release_gateway(scope, name)


@router.get("/{connection_id}", response_model=ConnectionView, operation_id="getConnection")
def get_connection(connection_id: str, services: ServicesDep, scope: ScopeDep) -> ConnectionView:
    return services.connections.get(scope, connection_id)


@router.delete(
    "/{connection_id}",
    response_model=DisconnectView,
    operation_id="deleteConnection",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def delete_connection(connection_id: str, services: ServicesDep, scope: ScopeDep) -> DisconnectView:
    """Remove the connection, its credentials, accounts and activities.
    Linked portfolios are archived (their snapshots stay). 409 while a
    linked portfolio has working orders, waiting tickets or a live stage
    above ``sim_paper``: the message names it and what to do first."""
    return services.connections.disconnect(scope, connection_id)


@router.get(
    "/{connection_id}/accounts",
    response_model=Page[BrokerAccountView],
    operation_id="listConnectionAccounts",
)
def list_accounts(
    connection_id: str, services: ServicesDep, scope: ScopeDep, page: PageDep
) -> Page[BrokerAccountView]:
    """External accounts seen on the connection, with the linked portfolio."""
    return page_of(services.connections.accounts(scope, connection_id), page)


@router.post(
    "/{connection_id}/link",
    response_model=LinkResultView,
    operation_id="linkConnectionAccount",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def link_account(
    connection_id: str, body: LinkAccountRequest, services: ServicesDep, scope: ScopeDep
) -> LinkResultView:
    """Link an external account to one of your broker portfolios (a new one
    when ``portfolio_id`` is omitted)."""
    return services.connections.link_account(scope, connection_id, body)


@router.post(
    "/sync",
    response_model=SyncAllView,
    operation_id="syncAllConnections",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def sync_all_connections(services: ServicesDep, scope: ScopeDep) -> SyncAllView:
    """Sync every one of your connections now (read-only at the providers).
    Answers 200 with ``ok`` (each sync that worked) and ``failed`` (each
    connection that could not sync, with a plain reason), so one broker
    that is down never hides the others."""
    return services.connections.sync_all(scope)


@router.post(
    "/{connection_id}/sync",
    response_model=SyncResultView,
    operation_id="syncConnection",
    dependencies=needs(Permission.PORTFOLIO_MANAGE),
)
def sync_connection(connection_id: str, services: ServicesDep, scope: ScopeDep) -> SyncResultView:
    """Sync now (read-only at the provider). A provider failure is a 200
    with ``status = "error"``; the connection records it and backs off."""
    return services.connections.sync(scope, connection_id)


@router.post(
    "/{connection_id}/key-check",
    response_model=ConnectionView,
    operation_id="checkConnectionKey",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def check_connection_key(
    connection_id: str, services: ServicesDep, scope: ScopeDep
) -> ConnectionView:
    """Ask a crypto exchange again what the key may do, and read the EU
    register of crypto firms again when the last reading is more than a day
    old. A key that can move money out stops every new order. An exchange
    that does not answer is a 200 with ``exchange.key_outcome =
    "unanswered"``, which never clears a stop. 422 for a connection whose
    keys are not checked."""
    return services.connections.check_key(scope, connection_id)


@router.post(
    "/{connection_id}/withdrawal-off",
    response_model=ConnectionView,
    operation_id="confirmWithdrawalOff",
    dependencies=needs(Permission.CONNECTION_MANAGE),
)
def confirm_withdrawal_off(
    connection_id: str,
    body: ConfirmWithdrawalOffRequest,
    services: ServicesDep,
    scope: ScopeDep,
) -> ConnectionView:
    """The trader's written word that withdrawal is off for their key. Only
    for an exchange that documents no way to ask, and needed there before
    the first order. ``statement`` is ``WITHDRAWAL IS OFF``."""
    return services.connections.confirm_withdrawal_off(scope, connection_id, body)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (Mount(router),)
