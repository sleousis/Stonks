"""The memory guard counts the lab's worker processes.

Tuning and the robustness tests run in processes of their own
(``lab/parallel.py``). A reading of the app's process alone misses them, so
a run could fill the machine while the guard saw nothing."""

from __future__ import annotations

import multiprocessing
import subprocess
import sys
from datetime import UTC, datetime
from typing import Any

import pytest

from stonks import memory
from stonks.app.memory_guard import MemoryGuard, job_memory_bytes
from stonks.config import JobsConfig, load_settings
from stonks.lab import parallel
from stonks.lab.parallel import ParallelSettings, ProcessBudget, planned_workers

MB = 2**20
GB = 2**30
HELD = 96 * MB


def _hold(ready: Any, release: Any) -> None:
    held = bytearray(HELD)
    held[::4096] = b"x" * len(held[::4096])  # every page is really used
    ready.set()
    release.wait(60)


@pytest.fixture
def workers():
    """Two worker processes that hold memory, started like the lab's."""
    ctx = multiprocessing.get_context("spawn")
    release = ctx.Event()
    started = []

    def start() -> None:
        for _ in range(2):
            ready = ctx.Event()
            process = ctx.Process(target=_hold, args=(ready, release), daemon=True)
            process.start()
            started.append(process)
            assert ready.wait(60)

    yield start
    release.set()
    for process in started:
        process.join(30)


def test_the_guards_reading_holds_the_memory_of_the_workers(workers):
    before = job_memory_bytes(duckdb=lambda: 0)
    workers()
    after = job_memory_bytes(duckdb=lambda: 0)
    assert before is not None and after is not None
    assert after - before >= 2 * HELD * 0.9


def test_a_process_is_read_by_its_id(workers):
    own = memory.process_private_bytes()
    workers()
    children = [memory.process_private_bytes(p.pid) for p in multiprocessing.active_children()]
    assert own is not None and len(children) == 2
    assert all(c is not None and c >= HELD * 0.9 for c in children)


def test_reading_memory_never_loads_what_the_sandbox_refuses():
    """A code strategy loads the lake, and with it ``stonks.memory``."""
    code = "import sys, stonks.memory; sys.exit('multiprocessing' in sys.modules)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == 0


def test_a_worker_that_ended_counts_zero():
    process = multiprocessing.get_context("spawn").Process(target=int)
    process.start()
    process.join(60)
    assert memory.worker_private_bytes() == 0


def test_the_apps_duckdb_cache_never_hides_the_workers():
    """DuckDB's reading is the app's own cache. When it is larger than the
    app's private bytes it takes nothing off the workers' share."""
    got = job_memory_bytes(private=lambda: GB, duckdb=lambda: 2 * GB, workers=lambda: 5 * GB)
    assert got == 5 * GB


def test_a_failed_read_of_the_workers_keeps_the_apps_reading():
    def broken() -> int:
        raise OSError("gone")

    assert job_memory_bytes(private=lambda: GB, duckdb=lambda: 0, workers=broken) == GB


def test_a_run_whose_workers_fill_the_memory_is_stopped():
    class Runner:
        stopped: list[str] = []

        def abort_research(self, reason: str, *, started_after: datetime | None = None):
            self.stopped.append(reason)
            return ["job_1"]

    grown = {"workers": GB}
    guard = MemoryGuard(
        Runner(),  # type: ignore[arg-type]
        limit=lambda: 8 * GB,
        probe=lambda: job_memory_bytes(
            private=lambda: 2 * GB, duckdb=lambda: 0, workers=lambda: grown["workers"]
        ),
        collect=lambda: None,
        now=lambda: datetime(2026, 12, 25, tzinfo=UTC),
    )
    assert guard.check() == []
    grown["workers"] = 7 * GB
    assert guard.check() == ["job_1"]


# ---- the pool fits the memory from the start ----------------------------------------


def test_the_shipped_settings_cap_the_pool_by_memory(monkeypatch):
    monkeypatch.setattr(parallel, "physical_memory_bytes", lambda: 31 * GB)
    monkeypatch.setattr(parallel, "default_max_workers", lambda: 32)
    shipped = load_settings().lab.parallel
    assert shipped == ParallelSettings()
    assert planned_workers(100, settings=shipped) == 11
    monkeypatch.setattr(parallel, "physical_memory_bytes", lambda: 8 * GB)
    assert planned_workers(100, settings=shipped) == 1


def test_the_apps_pools_fit_the_limit_the_guard_enforces(monkeypatch):
    """A pool planned past the guard's limit would only be stopped by it."""
    monkeypatch.setattr(parallel, "physical_memory_bytes", lambda: 31 * GB)
    monkeypatch.setattr(parallel, "default_max_workers", lambda: 32)
    budget = ProcessBudget()
    limit = int(31 * GB * JobsConfig().memory_fraction)
    budget.configure(ParallelSettings(), memory_limit=limit)
    assert budget.cap == 7
    budget.configure(ParallelSettings(), memory_limit=None)  # the guard is off
    assert budget.cap == 11
    budget.configure(ParallelSettings(worker_memory_gb=0.0, max_workers=20), memory_limit=limit)
    assert budget.cap == 20
    budget.configure(ParallelSettings(), memory_limit=GB)
    assert budget.cap == 1


def test_a_containers_memory_limit_counts_for_the_pool(monkeypatch):
    """In a container the machine is the container: its limit, not the
    host's RAM, says how many workers fit."""
    monkeypatch.setattr("stonks.memory.total_ram_bytes", lambda: 12 * GB)
    monkeypatch.setattr(parallel, "default_max_workers", lambda: 32)
    assert planned_workers(100, settings=ParallelSettings(worker_memory_gb=2.0)) == 2
