"""How much faster does a sweep run on many worker processes?
(REQ-LEAD-SPEED-7)

    uv run python -m tools.benchmark sweep [--workers 16 --count 256]

Runs the same tasks twice through the lab's one process pool
(``stonks.lab.parallel.run_tasks``): in one process, then on ``--workers``
processes. A task backtests momentum with one parameter set over a read-only
lake snapshot, as a tuning trial or a fold does, as many times as it takes
for a task to last at least one second. While the workers run, the free
memory of the machine is read every quarter second.

The report holds both times, the speedup, whether every score is identical
and the lowest free memory. Under 10 times faster, a score that differs or
free memory under the reserve prints a warning and still exits 0, like the
other benchmarks. Close other heavy work first: the figure is only about
Stonks on a machine that is otherwise idle.
"""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any

import pandas as pd

from stonks.assistant.memory import free_ram_bytes
from stonks.lab.parallel_settings import ParallelSettings

#: How much faster 16 workers have to be than one (REQ-LEAD-SPEED-7).
SPEEDUP_BAR = 10.0
#: Shortest task the requirement is about, in seconds.
TASK_SECONDS = 1.0
WORKERS = 16
TASKS = 256
GB = 1024**3


@dataclass(frozen=True)
class SweepTask:
    """One parameter set, backtested ``repeats`` times over the window."""

    lookback_days: int
    start: date
    end: date
    repeats: int = 1


def open_dataset(spec: Any) -> Any:
    """A worker's own connection to the snapshot."""
    return spec.open()


def score(dataset: Any, task: SweepTask) -> tuple[float, float]:
    """The final return and Sharpe of one parameter set."""
    from stonks.lab.backtesting import run_backtest
    from stonks.strategies.examples.momentum import Momentum

    found = (0.0, 0.0)
    for _ in range(task.repeats):
        strategy = Momentum({"lookback_days": task.lookback_days, "threshold": -1.0})
        report = run_backtest(strategy, dataset, (task.start, task.end))
        found = (report.final_return, report.sharpe)
    return found


class FreeMemory:
    """The least free memory seen while the block runs."""

    def __init__(self, every: float = 0.25) -> None:
        self._every = every
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)
        self.lowest: int | None = None

    def __enter__(self) -> FreeMemory:
        self._look()
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self._look()

    def _look(self) -> None:
        free = free_ram_bytes()
        if free is not None:
            self.lowest = free if self.lowest is None else min(self.lowest, free)

    def _watch(self) -> None:
        while not self._stop.wait(self._every):
            self._look()


def bench_sweep(
    workers: int = WORKERS,
    tasks: int = TASKS,
    *,
    task_seconds: float = TASK_SECONDS,
    n_tickers: int = 20,
    days: int = 750,
) -> dict[str, Any]:
    """Seconds for ``tasks`` tasks in one process and on ``workers``."""
    from stonks.lab.dataset import LabDataset
    from stonks.lab.parallel import dataset_snapshot, run_tasks
    from stonks.store.lake import DuckDBLake
    from tools.benchmark import seed_lake, tickers, workdir

    names = tickers(n_tickers)
    span = pd.bdate_range(end=date(2026, 9, 25), periods=days)
    start, end = span[0].date(), span[-1].date()
    settings = ParallelSettings(max_workers=workers)
    with workdir() as root:
        path = Path(root) / "lake.duckdb"
        seed_lake(path, names, days)
        lake = DuckDBLake(path)
        try:
            dataset = LabDataset(lake=lake, universe=names, start=start, end=end)
            with dataset_snapshot(dataset) as spec:
                one = SweepTask(20, start, end)
                mine = spec.open()  # the same file the workers read
                try:
                    score(mine, one)  # the first one also imports and warms up
                    began = time.perf_counter()
                    score(mine, one)
                    took = time.perf_counter() - began
                    repeats = max(1, math.ceil(task_seconds / took * 1.1))
                    sweep = [SweepTask(5 + i % 120, start, end, repeats) for i in range(tasks)]
                    began = time.perf_counter()
                    alone = run_tasks(score, sweep, payload=mine, max_workers=1)
                    serial = time.perf_counter() - began
                finally:
                    mine.lake.close()
                with FreeMemory() as memory:
                    began = time.perf_counter()
                    together = run_tasks(
                        score, sweep, setup=open_dataset, payload=spec, max_workers=workers
                    )
                    pooled = time.perf_counter() - began
        finally:
            lake.close()
    report = {
        "workers": workers,
        "tasks": tasks,
        "task_s": round(serial / tasks, 2),
        "one_process_s": round(serial, 1),
        "workers_s": round(pooled, 1),
        "speedup": round(serial / pooled, 1),
        "bar": SPEEDUP_BAR,
        "identical": alone == together,
        "lowest_free_gb": None if memory.lowest is None else round(memory.lowest / GB, 1),
        "reserve_gb": settings.memory_reserve_gb,
    }
    return {**report, "warnings": misses(report)}


def misses(report: dict[str, Any]) -> Sequence[str]:
    """What the requirement asks for and this run did not reach."""
    found = []
    if report["speedup"] < report["bar"]:
        found.append(
            f"{report['workers']} workers were {report['speedup']:g} times faster than one, "
            f"under {report['bar']:g} times"
        )
    if not report["identical"]:
        found.append("the scores of the two runs differ")
    free = report["lowest_free_gb"]
    if free is not None and free < report["reserve_gb"]:
        found.append(
            f"free memory went down to {free:g} GB, under the reserve of "
            f"{report['reserve_gb']:g} GB"
        )
    return found
