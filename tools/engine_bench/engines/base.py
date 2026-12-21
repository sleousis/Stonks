"""The seam every benchmarked engine sits behind (REQ-LEAD-SPEED-1).

An engine is one module in this package with one :class:`Engine`
subclass. ``prepare`` turns the shared CSV bars into the engine's own
input and is not timed. ``run`` is timed, in a fresh child process so its
peak memory is its own.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import ClassVar

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.rule import RuleRun


class Engine(ABC):
    #: The engine's name in commands and results.
    name: ClassVar[str]
    #: Order in the results table.
    order: ClassVar[int] = 100

    @abstractmethod
    def missing(self) -> str | None:
        """Why this engine cannot run on this machine, or ``None``."""

    @abstractmethod
    def version(self) -> str:
        """The exact version that ran."""

    @abstractmethod
    def prepare(self, case: Case, bars: Path, work: Path) -> None:
        """Convert ``bars`` (the shared CSV file) into ``work``."""

    @abstractmethod
    def run(self, case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
        """Run every trial of ``case`` from ``work``, one result per trial."""
