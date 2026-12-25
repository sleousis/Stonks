"""QuantConnect LEAN (Apache 2.0), measured, never used to trade (LEAD20).

The adapter that runs the case rule as a LEAN algorithm on local data is
not written yet, so this engine always reports why it did not run and every
case stays Not comparable (REQ-LEAD-SPEED-1 names the gap).
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.engines.base import Engine
from tools.engine_bench.rule import RuleRun

NOT_INSTALLED = "the LEAN command line tool is not installed on this machine"
NO_ADAPTER = "the LEAN adapter is not written yet"


class LeanEngine(Engine):
    name = "lean"
    order = 20

    def missing(self) -> str | None:
        if shutil.which("lean") is None:
            return NOT_INSTALLED
        return NO_ADAPTER

    def version(self) -> str:
        exe = shutil.which("lean")
        if exe is None:
            return ""
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        out = subprocess.run(
            [exe, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
            creationflags=flags,
        )
        return out.stdout.strip()

    def prepare(self, case: Case, bars: Path, work: Path) -> None:
        raise NotImplementedError(NO_ADAPTER)

    def run(self, case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
        raise NotImplementedError(NO_ADAPTER)
