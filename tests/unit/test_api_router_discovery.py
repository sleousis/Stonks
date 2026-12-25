"""REQ-API-CORE-11: routers are discovered from their package.

Each router module declares its routers and their auth group in
``MOUNTS``, so a new domain is one new module and no list is edited.
"""

from __future__ import annotations

import re
import sys
import textwrap
from pathlib import Path

import pytest
from fastapi import APIRouter
from fastapi.routing import APIRoute

from stonks.api import routers
from stonks.api.mounts import GROUPS, Mount, RouterDiscoveryError, discover_mounts
from stonks.core.discovery import public_modules


def _package(tmp_path: Path, name: str, modules: dict[str, str]) -> str:
    root = tmp_path / name
    root.mkdir()
    (root / "__init__.py").write_text("", encoding="utf-8")
    for module, body in modules.items():
        (root / f"{module}.py").write_text(textwrap.dedent(body), encoding="utf-8")
    sys.path.insert(0, str(tmp_path))
    return name


_ONE = """
    from fastapi import APIRouter
    from stonks.api.mounts import Mount
    router = APIRouter(prefix="/api/{name}")
    MOUNTS = (Mount(router),)
"""


@pytest.fixture
def clean_path():
    before = list(sys.path)
    loaded = set(sys.modules)
    yield
    sys.path[:] = before
    for name in set(sys.modules) - loaded:
        del sys.modules[name]


def test_a_new_module_is_mounted_without_editing_a_list(tmp_path: Path, clean_path) -> None:
    pkg = _package(
        tmp_path,
        "fake_routers_a",
        {
            "alpha": _ONE.replace("{name}", "alpha"),
            "beta": """
                from fastapi import APIRouter
                from stonks.api.mounts import Mount
                router = APIRouter(prefix="/api/beta")
                open_router = APIRouter(prefix="/api/beta-open")
                MOUNTS = (Mount(router), Mount(open_router, "public"))
            """,
            "_helpers": "VALUE = 1\n",
        },
    )
    mounts = discover_mounts(pkg)
    assert [(m.router.prefix, m.group) for m in mounts] == [
        ("/api/beta-open", "public"),
        ("/api/alpha", "api"),
        ("/api/beta", "api"),
    ]


def test_a_router_under_another_ones_prefix_is_mounted_first(tmp_path: Path, clean_path) -> None:
    """``/api/alpha/rankings`` is not the id in ``/api/alpha/{alpha_id}``,
    whatever the two modules are called."""
    pkg = _package(
        tmp_path,
        "fake_routers_d",
        {
            "alpha": _ONE.replace("{name}", "alpha"),
            "alphabet": _ONE.replace("{name}", "alphabet"),
            "rankings": _ONE.replace("{name}", "alpha/rankings"),
        },
    )
    assert [m.router.prefix for m in discover_mounts(pkg)] == [
        "/api/alpha/rankings",
        "/api/alpha",
        "/api/alphabet",
    ]


def test_a_module_without_mounts_is_refused(tmp_path: Path, clean_path) -> None:
    pkg = _package(tmp_path, "fake_routers_b", {"gamma": "X = 1\n"})
    with pytest.raises(RouterDiscoveryError, match="gamma"):
        discover_mounts(pkg)


def test_an_unknown_group_is_refused() -> None:
    with pytest.raises(ValueError, match="group"):
        Mount(APIRouter(), "everyone")  # type: ignore[arg-type]


def test_a_router_mounted_twice_is_refused(tmp_path: Path, clean_path) -> None:
    pkg = _package(
        tmp_path,
        "fake_routers_c",
        {
            "delta": """
                from fastapi import APIRouter
                from stonks.api.mounts import Mount
                router = APIRouter(prefix="/api/delta")
                MOUNTS = (Mount(router), Mount(router, "token"))
            """
        },
    )
    with pytest.raises(RouterDiscoveryError, match="twice"):
        discover_mounts(pkg)


def test_every_router_in_a_module_is_mounted_once() -> None:
    """A router a module defines but forgets in MOUNTS would be unreachable."""
    mounted = {id(m.router) for m in routers.MOUNTS}
    missing = [
        f"{module.__name__}.{attr}"
        for module in public_modules(routers, skip=())
        for attr, value in vars(module).items()
        if isinstance(value, APIRouter) and id(value) not in mounted
    ]
    assert missing == []
    assert len(mounted) == len(routers.MOUNTS)


def test_the_group_lists_follow_the_mounts() -> None:
    by_group = {
        "public": routers.PUBLIC_ROUTERS,
        "api": routers.API_ROUTERS,
        "token": routers.TOKEN_ROUTERS,
        "stream": routers.STREAM_ROUTERS,
        "metrics": routers.METRICS_ROUTERS,
    }
    assert set(by_group) == set(GROUPS)
    for group, listed in by_group.items():
        assert listed == [m.router for m in routers.MOUNTS if m.group == group]


def _sample(path: str) -> str:
    return re.sub(r"\{[^}]+\}", "x9", path)


def test_no_route_hides_behind_an_earlier_one() -> None:
    """Discovery sets the mount order (module names, and a router under
    another one's prefix first), so no route's path may also match a route
    mounted before it."""
    routes = [r for m in routers.MOUNTS for r in m.router.routes if isinstance(r, APIRoute)]
    hidden = []
    for i, route in enumerate(routes):
        sample = _sample(route.path)
        for earlier in routes[:i]:
            if earlier.path == route.path or not (earlier.methods & route.methods):
                continue
            if earlier.path_regex.match(sample):
                hidden.append(f"{route.path} behind {earlier.path}")
    assert hidden == []
