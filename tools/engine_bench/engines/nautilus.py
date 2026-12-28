"""NautilusTrader (LGPL 3.0), measured, never used to trade (LEAD20).

The adapter that runs the case rule in NautilusTrader's backtest engine is
not written yet, so this engine always reports why it did not run and every
case stays Not comparable (REQ-LEAD-SPEED-1 names the gap).
"""

from __future__ import annotations

import importlib.util
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as package_version
from pathlib import Path

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.engines.base import Engine
from tools.engine_bench.rule import RuleRun

NOT_INSTALLED = "NautilusTrader is not installed in this environment"
NO_ADAPTER = "the NautilusTrader adapter is not written yet"


class NautilusEngine(Engine):
    name = "nautilus"
    order = 10

    def missing(self) -> str | None:
        if importlib.util.find_spec("nautilus_trader") is None:
            return NOT_INSTALLED
        return NO_ADAPTER

    def version(self) -> str:
        try:
            return package_version("nautilus_trader")
        except PackageNotFoundError:
            return ""

    def prepare(self, case: Case, bars: Path, work: Path) -> None:
        raise NotImplementedError(NO_ADAPTER)

    def run(self, case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
        raise NotImplementedError(NO_ADAPTER)
