"""The component health the public status page reads, and where that page is.

``GET /api/status/components`` always needs a credential, even on loopback
(``tailscale serve`` hands tailnet requests to the app from 127.0.0.1): a
``status_probe`` token, which reaches this route and nothing else, or an
admin. It answers within about a second from each component's last
reading (P49) and carries no names, ids, tickers, amounts or error text.
"""

from __future__ import annotations

from fastapi import APIRouter

from stonks.api.deps import ServicesDep, SignedInDep, needs
from stonks.api.errors import PROBLEM_RESPONSES
from stonks.api.mounts import Mount
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.status_board import OutagesView, StatusComponentsView, StatusPageView
from stonks.auth import Permission
from stonks.slo.service import ServiceLevelsView

#: Mounted behind :func:`~stonks.api.deps.require_token`.
router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/status",
    tags=["status"],
    responses=PROBLEM_RESPONSES,
)
#: The page link for the console, behind the usual read auth.
page_router = APIRouter(
    route_class=SafeJSONRoute,
    prefix="/api/status",
    tags=["status"],
    responses=PROBLEM_RESPONSES,
)


@router.get(
    "/components",
    response_model=StatusComponentsView,
    operation_id="getStatusComponents",
    summary="Every component's coarse health, for the status page",
    dependencies=needs(Permission.STATUS_READ),
)
def status_components(services: ServicesDep) -> StatusComponentsView:
    """Each component's state (``up``, ``degraded``, ``down``, ``off`` or
    ``unknown``), a plain sentence, when it was measured and its age, plus
    the overall state. Always 200 while the app serves: a slow check is
    served from its last reading with ``refreshing`` set, a failed one
    shows ``unknown``."""
    return services.status_board.components()


@page_router.get(
    "/outages",
    response_model=OutagesView,
    operation_id="getStatusOutages",
    summary="What is down now, and since when",
)
def status_outages(services: ServicesDep, caller: SignedInDep) -> OutagesView:
    """The scheduler, the market data vendor, the data lake, the assistant
    model and the broker: each one that is down, with a plain sentence and
    since when, for the line the console shows. Empty while all is well. A
    broker outage is listed for admins and for people with a broker
    portfolio only. It answers within about a second from the last readings."""
    return services.status_board.outages(caller.scope if caller is not None else None)


@page_router.get(
    "/service-levels",
    response_model=ServiceLevelsView,
    operation_id="getServiceLevels",
    summary="The written service levels, their 28-day result and error budget",
    dependencies=needs(Permission.OPERATIONS_RUN),
)
def service_levels(services: ServicesDep) -> ServiceLevelsView:
    """Each service level (docs/slo.md) with its target, the share that was
    good over the last 28 days, and how much of this calendar quarter's
    error budget is used. Admins only. A missed target warns and never
    blocks anything."""
    return services.operations.service_levels()


@page_router.get(
    "/page",
    response_model=StatusPageView,
    operation_id="getStatusPage",
    summary="Where the public status page is",
)
def status_page(services: ServicesDep) -> StatusPageView:
    """``[status_board] page_url``, for the console's Status link (null when
    not set)."""
    return services.status_board.page()


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(page_router),
    Mount(router, "token"),
)
