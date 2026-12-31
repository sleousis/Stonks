"""NautilusTrader (LGPL 3.0), measured, never used to trade (LEAD20).

It is no dependency of Stonks. Install the pinned version for one command
only: ``uv run --with nautilus_trader==1.231.0 python -m
tools.engine_bench run``. Any other version does not run, so a result
always names the version it was checked with.

The case rule decides on a bar's close and fills at the next bar's open.
NautilusTrader fills a market order against the newest price the venue
has, so each bar becomes two events: a quote at its open, which the venue
trades on, and the bar itself at its close, which the strategy decides on.
A bar closes one second before the next open and an order takes a little
over a second to reach the venue, so it meets the quotes of that open and
never an older price. The doc says so beside the numbers, since the quotes
are extra work.
"""

from __future__ import annotations

import importlib.util
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.engines.base import Engine
from tools.engine_bench.rule import RuleRun

#: The one version the adapter is tested with.
PINNED = "1.231.0"
INSTALL = f"uv run --with nautilus_trader=={PINNED} python -m tools.engine_bench run"
NOT_INSTALLED = f"NautilusTrader is not installed in this environment. Run: {INSTALL}"


class NautilusEngine(Engine):
    name = "nautilus"
    order = 10

    def missing(self) -> str | None:
        if importlib.util.find_spec("nautilus_trader") is None:
            return NOT_INSTALLED
        if self.version() != PINNED:
            return f"NautilusTrader {self.version()} is installed, the adapter needs {PINNED}"
        return None

    def version(self) -> str:
        try:
            return package_version("nautilus_trader")
        except PackageNotFoundError:
            return ""

    def prepare(self, case: Case, bars: Path, work: Path) -> None:
        from tools.engine_bench.engines._nautilus_case import write_catalog

        write_catalog(case, bars, work)

    def run(self, case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
        from tools.engine_bench.engines._nautilus_case import run_case

        return run_case(case, work, cost)
