"""Router discovery (REQ-API-CORE-11).

Each public module in :mod:`stonks.api.routers` declares the routers it
adds and the auth group each one is mounted behind, in a module-level
``MOUNTS`` tuple. :func:`discover_mounts` reads them through
:mod:`stonks.core.discovery`, so a new domain is one new module and no
central list is edited.

The groups, in mount order:

- ``public``: open (probes, sign-in, token links that carry their own credential).
- ``api``: behind :func:`stonks.api.deps.authorize`.
- ``token``: always needs a principal, even for reads on loopback.
- ``stream``: runs its own auth dependency (the job event stream).
- ``metrics``: the scrape token or a loopback peer.

Within a group, routers come in module order. No route may match a route
mounted before it (``tests/unit/test_api_router_discovery.py``), so that
order never decides which route answers.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Literal, get_args

from fastapi import APIRouter

from stonks.core.discovery import public_modules

AuthGroup = Literal["public", "api", "token", "stream", "metrics"]

#: Every auth group, in mount order.
GROUPS: tuple[AuthGroup, ...] = get_args(AuthGroup)


class RouterDiscoveryError(RuntimeError):
    """A router module declares no ``MOUNTS``, or mounts a router twice."""


@dataclass(frozen=True)
class Mount:
    """One router and the auth group it is mounted behind."""

    router: APIRouter
    group: AuthGroup = "api"

    def __post_init__(self) -> None:
        if self.group not in GROUPS:
            raise ValueError(f"unknown auth group {self.group!r}, expected one of {GROUPS}")


def _declared(module: ModuleType) -> tuple[Mount, ...]:
    mounts = getattr(module, "MOUNTS", None)
    if mounts is None:
        raise RouterDiscoveryError(
            f"{module.__name__} declares no MOUNTS: add MOUNTS = (Mount(router),)"
        )
    for mount in mounts:
        if not isinstance(mount, Mount):
            raise RouterDiscoveryError(f"{module.__name__}.MOUNTS holds {mount!r}, not a Mount")
    return tuple(mounts)


def discover_mounts(package: ModuleType | str) -> list[Mount]:
    """Every ``Mount`` the public modules of ``package`` declare, ordered by
    group (see :data:`GROUPS`) and then by module."""
    found: list[Mount] = []
    seen: dict[int, str] = {}
    for module in public_modules(package, skip=()):
        for mount in _declared(module):
            if id(mount.router) in seen:
                raise RouterDiscoveryError(
                    f"{module.__name__} mounts a router twice (first in {seen[id(mount.router)]})"
                )
            seen[id(mount.router)] = module.__name__
            found.append(mount)
    return sorted(found, key=lambda m: GROUPS.index(m.group))
