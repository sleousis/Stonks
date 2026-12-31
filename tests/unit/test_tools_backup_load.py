"""The owner's backup timing under load (REQ-OPS-PERF-8, REQ-OPS-PERF-10)."""

from __future__ import annotations

from datetime import date

from tools import backup_load
from tools.backup_load import BackupLoad, PageTimes, measure

GOOD = [PageTimes("/api/health", 100, 0, 20.0), PageTimes("/api/orders?limit=50", 100, 0, 90.0)]


def _app(statuses: list[str], *, orders_down: bool = False):
    """A fake app whose backup job walks through ``statuses``."""
    left = iter(statuses)

    def call(method: str, path: str):
        if method == "POST":
            assert path == "/api/backups"
            return {"id": "job1", "kind": "backup", "status": "queued"}
        if path == "/api/jobs/job1":
            return {"status": next(left)}
        if path.startswith("/api/backups"):
            return {
                "items": [
                    {"created_at": "2026-01-01T00:00:00Z", "size_bytes": 1},
                    {"created_at": "2026-01-02T00:00:00Z", "size_bytes": 5_000_000_000},
                ]
            }
        if orders_down and path.startswith("/api/orders"):
            raise TimeoutError("no answer")
        return {}

    return call


def _measure(call):
    return measure(call, poll_seconds=0.01, pause_seconds=0.001)


def test_it_reads_both_pages_until_the_backup_has_ended():
    result = _measure(_app(["running", "running", "succeeded"]))
    assert result.status == "succeeded" and result.size_bytes == 5_000_000_000
    assert [p.path for p in result.pages] == list(backup_load.PATHS)
    assert all(p.reads > 0 and p.failed == 0 for p in result.pages)
    assert result.problems() == []


def test_failed_reads_are_counted_and_miss_the_budget():
    result = _measure(_app(["running", "succeeded"], orders_down=True))
    orders = result.pages[1]
    assert orders.reads == 0 and orders.failed > 0
    assert any("no read finished" in p for p in result.problems())


def test_a_failed_backup_never_passes_as_a_fast_one():
    result = _measure(_app(["failed"]))
    assert result.size_bytes is None
    assert any("ended as failed" in p for p in result.problems())


def test_each_missed_budget_is_named():
    slow = BackupLoad("succeeded", 3700, [PageTimes("/api/health", 9, 0, 501.0), GOOD[1]], 1)
    assert [p.split(":")[0] for p in slow.problems()] == [
        "the backup took 62 minutes, the budget is 60",
        "/api/health",
    ]
    assert BackupLoad("succeeded", 3600, GOOD, 1).problems() == []


def test_the_table_is_ready_for_the_capacity_page():
    text = BackupLoad("succeeded", 600, GOOD, 5_000_000_000).markdown(date(2026, 12, 29))
    assert "| Backup size | 5.0 GB | |" in text and "| Backup time | 10.0 min (succeeded)" in text
    assert "p95 90 ms, 100 reads, 0 failed" in text
