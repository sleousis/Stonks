"""Start-up stays light: settings and the CLI load no heavy optional library.

Performance plan rows 4 and 15. ``stonks.config`` is imported by every CLI
call, every spawned lab worker and the API, so a heavy library it pulls in
is paid on each of them. scipy, the Alpaca SDK, the MCP SDK and optuna are
imported where they are used, never at start-up.
"""

from __future__ import annotations

import json
import subprocess
import sys

import pytest

HEAVY = ("scipy", "alpaca", "mcp", "optuna")

_PROBE = """
import json, sys
import {module}
print(json.dumps(sorted({{m.split('.')[0] for m in sys.modules}})))
"""


def _loaded(module: str) -> set[str]:
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE.format(module=module)],
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    return set(json.loads(proc.stdout.strip().splitlines()[-1]))


@pytest.mark.parametrize("module", ["stonks.config", "stonks.cli"])
def test_start_up_loads_no_heavy_library(module: str) -> None:
    heavy = sorted(set(HEAVY) & _loaded(module))
    assert heavy == [], f"{module} loads {heavy}: import them inside the functions that use them"


def test_auth_router_loads_no_mcp() -> None:
    assert "mcp" not in _loaded("stonks.api.routers.auth")


def test_brokers_package_loads_no_alpaca_until_asked() -> None:
    assert "alpaca" not in _loaded("stonks.execution.brokers")


def test_brokers_package_still_exports_alpaca_broker() -> None:
    from stonks.execution.brokers import AlpacaBroker
    from stonks.execution.brokers.alpaca import AlpacaBroker as Direct

    assert AlpacaBroker is Direct


@pytest.mark.parametrize("module", ["stonks.stats.hac", "stonks.stats.pbo", "stonks.stats.sharpe"])
def test_stats_modules_load_no_scipy(module: str) -> None:
    assert "scipy" not in _loaded(module)
