"""A coarse guard on the playbook engine's speed (design 7 and 8): on the
golden lake, the playbook defaults take at most twice the classic time
(best of two runs each). The real budget, 1.5 times classic on one S&P 500
backtest, is measured before a release (docs/strategies/investments-swing.md,
"Speed")."""

from __future__ import annotations

import time
from typing import Any

import pytest

from tests.unit.test_investments_swing_golden import PARAMS, build_lake, compute_outputs

PLAYBOOK: dict[str, Any] = {k: v for k, v in PARAMS.items() if k != "rule_preset"}


@pytest.fixture(scope="module")
def golden_lake(tmp_path_factory):
    lake = build_lake(tmp_path_factory.mktemp("swing_speed") / "lake.duckdb")
    yield lake
    lake.close()


def _best_of(n: int, lake: Any, params: dict[str, Any]) -> float:
    best = float("inf")
    for _ in range(n):
        t0 = time.perf_counter()
        compute_outputs(lake, params)
        best = min(best, time.perf_counter() - t0)
    return best


def test_playbook_is_at_most_twice_classic(golden_lake):
    compute_outputs(golden_lake, PARAMS)  # warm imports and caches
    classic = _best_of(2, golden_lake, PARAMS)
    playbook = _best_of(2, golden_lake, PLAYBOOK)
    assert playbook <= 2.0 * classic, f"playbook {playbook:.2f}s vs classic {classic:.2f}s"
