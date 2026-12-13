"""Screens, universes, factors, calendars and breadth are research only: no
code of theirs reaches an order (REQ-UNIV-XC-10, REQ-UNIV-SALRT-7).

The test reads every import, the ones inside functions too, so it needs no
run of the code and cannot be dodged with a lazy import."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

import stonks

ROOT = Path(stonks.__file__).parent

#: Packages and services of the area.
RESEARCH = (
    "screener",
    "universes",
    "factors",
    "calendars",
    "app/screener.py",
    "app/screen_alerts.py",
    "app/universes.py",
    "app/indices.py",
    "app/factors.py",
    "app/calendars.py",
    "app/market_breadth.py",
)
#: What places, drafts or sizes an order.
TRADING = (
    "stonks.execution",
    "stonks.production.tick",
    "stonks.portfolio.pipeline",
    "stonks.app.orders",
    "stonks.app.manual_orders",
    "stonks.app.order_drafts",
    "stonks.app.tickets",
    "stonks.app.ticks",
)


def _files(area: str) -> list[Path]:
    path = ROOT / area
    return [path] if path.suffix else sorted(path.rglob("*.py"))


def trading_imports(source: str, package: str = "stonks.screener") -> list[str]:
    """The trading modules ``source`` (a module in ``package``) imports."""
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        names: list[str] = []
        if isinstance(node, ast.Import):
            names = [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                parts = package.split(".")
                parent = ".".join(parts[: len(parts) - node.level + 1])
                base = f"{parent}.{base}".rstrip(".")
            names = [base, *(f"{base}.{a.name}" for a in node.names)]
        found += [n for n in names if any(n == t or n.startswith(t + ".") for t in TRADING)]
    return found


@pytest.mark.parametrize("area", RESEARCH)
def test_research_code_never_imports_trading_code(area):
    files = _files(area)
    assert files and all(f.exists() for f in files), f"{area} moved: update this test"
    bad = {}
    for file in files:
        package = ".".join(("stonks", *file.relative_to(ROOT).parts[:-1]))
        hits = trading_imports(file.read_text(encoding="utf-8"), package)
        if hits:
            bad[str(file.relative_to(ROOT))] = hits
    assert not bad, f"research code must not place, draft or size an order: {bad}"


@pytest.mark.parametrize("name", TRADING)
def test_the_trading_modules_exist(name):
    """A renamed module would leave the guard looking for nothing."""
    path = ROOT.joinpath(*name.split(".")[1:])
    assert path.is_dir() or path.with_suffix(".py").exists()


@pytest.mark.parametrize(
    "source",
    [
        "from stonks.execution.brokers import simulated",
        "import stonks.production.tick",
        "from stonks.production import tick",
        "from ..production import tick",
        "from ..app.orders import OrdersService",
        "def f():\n    from stonks.app.manual_orders import ManualOrdersService",
    ],
)
def test_the_guard_sees_every_kind_of_import(source):
    assert trading_imports(source)


def test_the_guard_lets_research_imports_through():
    assert not trading_imports("from stonks.production.ledger import x\nimport stonks.store.lake")
