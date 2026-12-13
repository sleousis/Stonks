"""The operational halt's reason says when it names only part of the failing
checks, so a page never reads ten tickers as all of them (REQ-DATA-FRESH-8)."""

from __future__ import annotations

from datetime import UTC, datetime

from stonks.production.halts import sync_operational_halt
from stonks.production.health import HealthCheck, HealthReport
from stonks.store.state import SqliteState


def _halt_reason(tmp_path, stale: int) -> str:
    checks = [HealthCheck(f"freshness:T{i:02d}.US", False, "old") for i in range(stale)]
    with SqliteState(tmp_path / "state.sqlite") as state:
        state.migrate()
        report = HealthReport(checks=checks, checked_at=datetime.now(UTC))
        halt = sync_operational_halt(state, report)
    assert halt is not None
    return halt.reason


def test_ten_stale_tickers_are_all_named(tmp_path):
    reason = _halt_reason(tmp_path, 10)
    assert reason.endswith("freshness:T09.US") and "more" not in reason


def test_past_ten_the_reason_counts_the_rest(tmp_path):
    assert _halt_reason(tmp_path, 13).endswith("freshness:T09.US and 3 more")
