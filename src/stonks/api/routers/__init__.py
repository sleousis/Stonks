"""One router module per domain, discovered (REQ-API-CORE-11).

Adding a domain is one new module here that declares
``MOUNTS = (Mount(router),)``; no list is edited. A ``Mount`` names the
auth group the router sits behind (:mod:`stonks.api.mounts`). The group
lists below are built from the modules, for the app and for the tests
that walk every route.
"""

from __future__ import annotations

from fastapi import APIRouter

from stonks.api.mounts import AuthGroup, Mount, discover_mounts

#: Every router and its auth group, in mount order.
MOUNTS: list[Mount] = discover_mounts(__name__)


def _group(group: AuthGroup) -> list[APIRouter]:
    return [m.router for m in MOUNTS if m.group == group]


#: Routers mounted behind the auth dependency.
API_ROUTERS: list[APIRouter] = _group("api")

#: Routers that always need a principal, even for reads on loopback.
TOKEN_ROUTERS: list[APIRouter] = _group("token")

#: Routers that run their own auth dependency instead of :func:`authorize`
#: (the job event stream also accepts a job-scoped ``?token=``).
STREAM_ROUTERS: list[APIRouter] = _group("stream")

#: Routers that stay open (liveness and readiness probes, sign-in, which
#: checks its own credentials, the market hours the landing page shows, and
#: the token links: the calendar feed and one-click unsubscribe).
PUBLIC_ROUTERS: list[APIRouter] = _group("public")

#: ``GET /metrics``: the scrape token or a loopback peer (``authorize_metrics``).
METRICS_ROUTERS: list[APIRouter] = _group("metrics")
