"""A coarse guard on the playbook engine's speed (design 7 and 8): on the
golden lake, the playbook defaults take at most twice the classic time
(best of two runs each). Times are this process's CPU seconds, taken in
turns, with coverage tracing paused: on CI the tracer slows the playbook's
Python more than the classic path, and wall time on a busy runner (other
xdist workers on the same cores) drifts between runs, so the check failed
at a ratio of 2.01 to 2.02 where the untraced CPU ratio is about 1.75. The
real budget, 1.5 times classic on one S&P 500
backtest, is measured before a release (docs/strategies/investments-swing.md,
"Speed")."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import pytest

from tests.unit.test_investments_swing_golden import PARAMS, build_lake, compute_outputs

PLAYBOOK: dict[str, Any] = {k: v for k, v in PARAMS.items() if k != "rule_preset"}


@pytest.fixture(scope="module")
def golden_lake(tmp_path_factory):
    lake = build_lake(tmp_path_factory.mktemp("swing_speed") / "lake.duckdb")
    yield lake
    lake.close()


@contextmanager
def _untraced() -> Iterator[None]:
    """Pause coverage (pytest-cov on CI) while timing, if it runs."""
    try:
        from coverage import Coverage
    except ImportError:  # pragma: no cover - coverage is a dev dependency
        yield
        return
    cov = Coverage.current()
    if cov is None:
        yield
        return
    cov.stop()
    try:
        yield
    finally:
        cov.start()


def _cpu_seconds(lake: Any, params: dict[str, Any]) -> float:
    with _untraced():
        t0 = time.process_time()
        compute_outputs(lake, params)
        return time.process_time() - t0


def test_playbook_is_at_most_twice_classic(golden_lake):
    compute_outputs(golden_lake, PARAMS)  # warm imports and caches
    classic = playbook = float("inf")
    for _ in range(2):  # in turns, so both see the same machine
        classic = min(classic, _cpu_seconds(golden_lake, PARAMS))
        playbook = min(playbook, _cpu_seconds(golden_lake, PLAYBOOK))
    assert playbook <= 2.0 * classic, f"playbook {playbook:.2f}s vs classic {classic:.2f}s"
