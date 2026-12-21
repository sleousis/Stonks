"""The one process pool in Stonks: tuning trials, survival-test
permutations and folds all fan out through :func:`run_tasks`. (Long work
that must be stoppable one task at a time, a model refit, runs through
``lab.isolated.run_isolated`` instead.)

:func:`run_tasks` is an ordered map over a ``spawn`` process pool with
per-worker state: ``setup(payload)`` runs once in each worker (for example
to open that worker's own DuckDB connection) and ``task_fn(state, task)``
runs once per task. Results come back in task order. With
``max_workers=1`` (or fewer than two tasks) the same two functions run in
this process, with ``payload`` never pickled — that is the serial path the
parallel one must match.

Determinism (output identical for any worker count):

- results always come back in task order;
- every random seed is drawn in the parent, before dispatch: either put
  it in the task yourself, or pass ``root_seed`` and task ``i`` gets
  ``task_seeds(root_seed, n)[i]`` (``numpy.random.SeedSequence(root_seed)
  .spawn(n)[i]``), which also seeds the global ``random`` / ``numpy.random``
  state for that task (restored afterwards in-process), so even code that
  uses the global RNGs is reproducible;
- a task must depend only on ``(state, task)``, never on which worker ran
  it or in what order.

Nested pools are forbidden: inside a worker, :func:`run_tasks` always
runs in-process (a task that tunes runs its inner tuner serially).

``checkpoint`` (a callable run in the parent before each task in-process,
and after each result on the pool path) is the cooperative-cancellation
hook: whatever it raises stops the run, pending tasks are cancelled and
the exception propagates.

Lake access from workers goes through a :class:`LakeSnapshot`: a
ticker- and window-scoped DuckDB file (the universe plus every ticker the
strategy reads, see ``lab.dataset.data_tickers``) built once per run in a temp
directory, opened ``read_only`` by each worker (one connection per
worker), so workers never contend with the API or ingest for the lake's
write lock, and the data behind the run cannot change under it. A
snapshot lives only as long as the run that built it (never reused, so
never stale) and is deleted after the pool has shut down, when no worker
holds the file any more (Windows cannot delete open files). When the
source keeps its bars in Parquet (roadmap 10.4) the snapshot file holds
everything but the bars, and the universe's bar partitions are hard-linked
(copied across volumes) into ``<snapshot dir>/bars``: workers read the
files directly, and since writers replace files rather than modify them,
the run's bars still cannot change under it.
:func:`dataset_snapshot` wraps a ``LabDataset`` into a picklable
:class:`DatasetSpec` over such a snapshot.

Handles carry live objects into workers without making them picklable in
general: in this process they hand back the object itself; pickled (only
when a pool is used) they serialize a portable copy, once, and rebuild it
in the worker.

- :class:`PortableStrategy` — a strategy, via its own ``save`` / ``load``
  (the registry's round-trip contract, so fitted state comes along).
- :class:`PortableLake` — a lake's universe tables (everything but
  ``bars``, see ``lab.lake_copy``), rebuilt in the worker as a private
  in-memory lake: one DuckDB connection per worker, none shared.

``max_workers=None`` means the run's cap when one is set
(:func:`run_max_workers`), else :func:`default_max_workers`: the
``STONKS_LAB_MAX_WORKERS`` environment variable when set, else
``os.cpu_count()``. :class:`ParallelSettings` is the settings-model form
(``max_workers=0`` for all cores, capped at :data:`MAX_AUTO_WORKERS`).
With ``worker_memory_gb`` set it also never starts more workers than fit
in the machine's memory less ``memory_reserve_gb`` (each lab worker holds
the run's bars and a strategy's caches, so a wide universe can run out of
memory before it runs out of cores).

Over every run in the process, :data:`PROCESS_BUDGET` holds the worker
processes the pools use at once to the ``[lab.parallel]`` cap (the app
sets it at start). A pool asks it for its workers; when the budget has
fewer than two left the work runs in-process instead, so two lab jobs in
the general job pool never start twice the cap (REQ-LAB-PAR-6).

A lab run sets its ``[lab.parallel]`` worker count as the run's cap
(``LabRunner`` does this): inside it no pool, in the tuner, the heatmap or
any survival test, uses more workers than the cap, whatever the test's
own options say. With a cap of 1 nothing in the run starts a pool.

Workers start with single-threaded BLAS/OpenMP (``OPENBLAS_NUM_THREADS``
etc. set to ``ParallelSettings.blas_threads``, default 1, unless the user
set them): the pool is the parallelism, N
workers x N BLAS threads would oversubscribe the CPU, and OpenBLAS commits
per-thread buffers at import (~0.8 GB per process on a 32-core machine,
enough to exhaust the commit limit with 32 workers).
"""

from __future__ import annotations

import dataclasses
import multiprocessing
import os
import queue as queue_module
import random
import shutil
import tempfile
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from concurrent.futures import Future, ProcessPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from stonks.core.cancel import checkpoint as job_checkpoint
from stonks.core.progress import WorkerMessage, WorkerReporter, current, step, tracking
from stonks.core.protocols import Strategy
from stonks.lab.lake_copy import copy_universe_lake
from stonks.lab.scratch_lake import ScratchLake
from stonks.logging import get_logger
from stonks.store.bars import ParquetBarStore, bars_relation
from stonks.store.duck import registered
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.lab.parallel")

MAX_WORKERS_ENV = "STONKS_LAB_MAX_WORKERS"

#: Cap on ``ParallelSettings(max_workers=0)``: past this, process start-up
#: and snapshot opening cost more than the extra workers bring.
MAX_AUTO_WORKERS = 32

#: Thread-count variables pinned in workers (unless already set).
_THREAD_ENV = ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS")

# Per-worker state set by ``_init_worker`` (one value per worker process).
_WORKER_STATE: Any = None
# True in pool workers: ``run_tasks`` then never starts a nested pool.
_IN_WORKER = False
#: The running lab run's worker cap (``None`` outside a capped run).
_RUN_MAX_WORKERS: ContextVar[int | None] = ContextVar("stonks_lab_run_max_workers", default=None)


class ParallelSettings(BaseModel):
    """How lab work spreads over processes (``[lab.parallel]``)."""

    model_config = ConfigDict(frozen=True)

    #: Worker processes; 0 means every core (:func:`default_max_workers`,
    #: capped at :data:`MAX_AUTO_WORKERS`), 1 runs in-process.
    max_workers: int = Field(default=0, ge=0)
    #: BLAS/OpenMP threads per worker.
    blas_threads: int = Field(default=1, ge=1)
    #: Peak memory of one worker in GB. Above 0 the pool starts at most the
    #: workers that fit in the machine's memory less ``memory_reserve_gb``
    #: (at least one); 0 (the default) turns the memory cap off.
    worker_memory_gb: float = Field(default=0.0, ge=0.0)
    #: Memory kept for the app, the OS and the parent process, in GB.
    memory_reserve_gb: float = Field(default=8.0, ge=0.0)

    def resolved_workers(self) -> int:
        if self.max_workers == 0:
            workers = min(MAX_AUTO_WORKERS, resolve_max_workers(None))
        else:
            workers = self.max_workers
        cap = self.memory_cap()
        return workers if cap is None else min(workers, cap)

    def memory_cap(self) -> int | None:
        """The workers that fit in memory (at least 1), or ``None`` when the
        cap is off or the machine's memory is unknown."""
        if self.worker_memory_gb <= 0:
            return None
        total = physical_memory_bytes()
        if total is None:
            return None
        free_gb = total / 1024**3 - self.memory_reserve_gb
        return max(1, int(free_gb // self.worker_memory_gb))


class ProcessBudget:
    """The worker processes every pool of this process may run at once.

    ``cap=None`` grants whatever a pool asks. A reservation that would get
    fewer than two processes gets none: its work then runs in-process, the
    calling thread, which starts no extra process."""

    def __init__(self, cap: int | None = None) -> None:
        self._lock = threading.Lock()
        self._in_use = 0
        self._cap: int | None = None
        self.set_cap(cap)

    @property
    def cap(self) -> int | None:
        return self._cap

    @property
    def in_use(self) -> int:
        return self._in_use

    def set_cap(self, cap: int | None) -> None:
        if cap is not None and cap < 1:
            raise ValueError("cap must be >= 1")
        self._cap = cap

    def configure(self, settings: ParallelSettings) -> None:
        """Cap at ``settings``' resolved worker count (``[lab.parallel]``)."""
        self.set_cap(settings.resolved_workers())

    @contextmanager
    def reserve(self, wanted: int) -> Iterator[int]:
        """Hold up to ``wanted`` processes; yields the pool size to use
        (1 means run in-process)."""
        with self._lock:
            granted = wanted if self._cap is None else min(wanted, self._cap - self._in_use)
            if granted < 2:
                granted = 0
            self._in_use += granted
        try:
            yield max(granted, 1)
        finally:
            with self._lock:
                self._in_use -= granted


#: The process-wide budget every :func:`run_tasks` pool reserves from.
PROCESS_BUDGET = ProcessBudget()


def physical_memory_bytes() -> int | None:
    """The machine's physical memory in bytes, or ``None`` when unknown."""
    try:
        if os.name == "nt":
            import ctypes

            class _MemoryStatus(ctypes.Structure):
                _fields_ = (
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                )

            status = _MemoryStatus()
            status.dwLength = ctypes.sizeof(_MemoryStatus)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
                return None
            return int(status.ullTotalPhys)
        return int(os.sysconf("SC_PAGE_SIZE")) * int(os.sysconf("SC_PHYS_PAGES"))
    except (AttributeError, OSError, ValueError):
        return None


@contextmanager
def run_max_workers(cap: int | None) -> Iterator[None]:
    """Cap every pool started inside the block at ``cap`` workers (``None``
    lifts any cap). The default worker count inside the block is ``cap``
    too. Scoped to the current context, so concurrent runs in other
    threads keep their own cap."""
    if cap is not None and cap < 1:
        raise ValueError("cap must be >= 1")
    token = _RUN_MAX_WORKERS.set(cap)
    try:
        yield
    finally:
        _RUN_MAX_WORKERS.reset(token)


def default_max_workers() -> int:
    """``STONKS_LAB_MAX_WORKERS`` if set, else the machine's CPU count."""
    env = os.environ.get(MAX_WORKERS_ENV)
    if env:
        return max(1, int(env))
    return os.cpu_count() or 1


def resolve_max_workers(max_workers: int | None) -> int:
    """``max_workers``, or for ``None`` the run's cap when set, else
    :func:`default_max_workers`."""
    if max_workers is None:
        cap = _RUN_MAX_WORKERS.get()
        return cap if cap is not None else default_max_workers()
    if max_workers < 1:
        raise ValueError("max_workers must be >= 1")
    return max_workers


def planned_workers(
    n_tasks: int, *, max_workers: int | None = None, settings: ParallelSettings | None = None
) -> int:
    """How many processes :func:`run_tasks` will use for ``n_tasks`` tasks
    with these options (1 inside a worker: pools never nest). Callers use
    it to skip pool-only preparation, such as a lake snapshot, when the
    run will stay in-process."""
    if max_workers is None and settings is not None:
        requested = settings.resolved_workers()
    else:
        requested = resolve_max_workers(max_workers)
    cap = _RUN_MAX_WORKERS.get()
    if cap is not None:
        requested = min(requested, cap)
    if _IN_WORKER:
        requested = 1
    return min(requested, n_tasks)


def task_seeds(root_seed: int, n: int) -> list[int]:
    """Seed of each of ``n`` tasks: ``SeedSequence(root_seed).spawn(n)[i]``
    as a 32-bit int. Task ``i``'s seed does not depend on ``n``."""
    return [int(child.generate_state(1)[0]) for child in np.random.SeedSequence(root_seed).spawn(n)]


def run_tasks[T, R](
    task_fn: Callable[[Any, T], R],
    tasks: Sequence[T],
    *,
    setup: Callable[[Any], Any] | None = None,
    payload: Any = None,
    max_workers: int | None = None,
    settings: ParallelSettings | None = None,
    root_seed: int | None = None,
    checkpoint: Callable[[], None] | None = None,
    on_result: Callable[[int, R], None] | None = None,
    label: str | None = None,
    unit: str | None = None,
    task_label: Callable[[int], str] | None = None,
    count_into: Any = None,
    task_offset: int = 0,
    done: Mapping[int, R] | None = None,
) -> list[R]:
    """``[task_fn(state, t) for t in tasks]`` with ``state = setup(payload)``
    built once per worker (``payload`` itself when ``setup`` is None).

    ``max_workers`` wins over ``settings``; with neither, every core. With
    ``root_seed`` each task runs with the global RNGs seeded from
    :func:`task_seeds`. ``checkpoint`` is the cancellation hook (see the
    module doc). ``on_result(i, result)`` runs in this process as each
    result arrives, in task order, so a caller can keep finished work even
    when a later task, or a cancel, stops the run. A pool that stops early
    waits for the tasks its workers already hold, and those results reach
    ``on_result`` too.

    ``done`` holds results known before the call (a run a restart parked),
    by task index: those tasks count as finished and do not run, every other
    task keeps its own seed, and the returned list has all of them.

    Progress (``stonks.core.progress``, only when a tracker is bound): the
    tasks are one step labelled ``label`` and counted in ``unit``s
    (defaults "Tasks" and "task"), or counted into the open step
    ``count_into`` instead. A finished task counts as soon as it finishes,
    in any order. Each task runs inside its own step ``task-{i}``
    (labelled ``task_label(i)``, else "{Unit} {i+1}"), so whatever it
    reports, even inside a worker process, lands under it (``task_offset``
    shifts the keys, for callers counting several batches into one step).
    On the pool path a task's node shows once it reports something inside
    itself. Progress never changes seeds or results.

    ``task_fn`` and ``setup`` must be module-level functions and, in the
    parallel case, ``payload``, the tasks and the results picklable.
    Exceptions raised by a task propagate."""
    tasks = list(tasks)
    known = dict(done or {})
    args = (
        task_fn,
        tasks,
        setup,
        payload,
        max_workers,
        settings,
        root_seed,
        checkpoint,
        on_result,
        known,
    )
    if not current().active:
        return _run(*args, None)
    unit = unit or "task"
    names = [
        task_label(i) if task_label is not None else f"{unit.capitalize()} {i + 1}"
        for i in range(len(tasks))
    ]
    if count_into is not None:
        return _run(*args, _Counter(count_into, names, task_offset))
    key = _plural(unit).replace(" ", "-")
    with step(key, label or _plural(unit).capitalize(), total=len(tasks), unit=unit) as counted:
        return _run(*args, _Counter(counted, names, task_offset))


def _plural(unit: str) -> str:
    if unit.endswith("s"):
        return unit
    if unit.endswith("y") and unit[-2:-1] not in "aeiou":
        return f"{unit[:-1]}ies"
    return f"{unit}s"


@dataclasses.dataclass(frozen=True)
class _Counter:
    """Where ``run_tasks`` reports: the counted step and each task's label."""

    handle: Any
    names: list[str]
    offset: int = 0


def _run[T, R](
    task_fn: Callable[[Any, T], R],
    tasks: list[T],
    setup: Callable[[Any], Any] | None,
    payload: Any,
    max_workers: int | None,
    settings: ParallelSettings | None,
    root_seed: int | None,
    checkpoint: Callable[[], None] | None,
    on_result: Callable[[int, R], None] | None,
    known: dict[int, R],
    counter: _Counter | None,
) -> list[R]:
    if known and counter is not None:
        counter.handle.advance(len(known))
    if len(known) >= len(tasks):
        return [known[i] for i in range(len(tasks))]
    args = (
        task_fn,
        tasks,
        setup,
        payload,
        settings,
        root_seed,
        checkpoint,
        on_result,
        known,
        counter,
    )
    wanted = planned_workers(len(tasks) - len(known), max_workers=max_workers, settings=settings)
    if wanted <= 1:
        return _run_planned(1, *args)
    with PROCESS_BUDGET.reserve(wanted) as workers:
        if workers < wanted:
            _log.info("parallel.budget_limited", wanted=wanted, workers=workers)
        return _run_planned(workers, *args)


def _run_planned[T, R](
    workers: int,
    task_fn: Callable[[Any, T], R],
    tasks: list[T],
    setup: Callable[[Any], Any] | None,
    payload: Any,
    settings: ParallelSettings | None,
    root_seed: int | None,
    checkpoint: Callable[[], None] | None,
    on_result: Callable[[int, R], None] | None,
    known: dict[int, R],
    counter: _Counter | None,
) -> list[R]:
    """:func:`_run` with its pool size settled (1 runs in-process). Without
    a ``checkpoint`` of its own the running job's is used, so a cancel or the
    time limit stops every pool."""
    checkpoint = checkpoint or job_checkpoint
    seeds: list[int | None] = (
        list(task_seeds(root_seed, len(tasks))) if root_seed is not None else [None] * len(tasks)
    )
    blas = settings.blas_threads if settings is not None else 1
    if workers <= 1:
        with _blas_limit(blas):
            state = setup(payload) if setup is not None else payload
            results: list[R] = []
            for i, (task, seed) in enumerate(zip(tasks, seeds, strict=True)):
                if i in known:
                    results.append(known[i])
                    continue
                if checkpoint is not None:
                    checkpoint()
                if counter is None:
                    results.append(_call_seeded(task_fn, state, task, seed))
                else:
                    with step(f"task-{counter.offset + i}", counter.names[i]):
                        results.append(_call_seeded(task_fn, state, task, seed))
                    counter.handle.advance()
                if on_result is not None:
                    on_result(i, results[-1])
        return results
    bridge = _Bridge.open(counter) if counter is not None else None
    try:
        with (
            pinned_thread_env(blas),
            ProcessPoolExecutor(
                max_workers=workers,
                mp_context=multiprocessing.get_context("spawn"),
                initializer=_init_worker,
                initargs=(setup, payload, bridge.queue if bridge is not None else None),
            ) as pool,
        ):
            futures: dict[int, Future[R]] = {}
            for i, (task, seed) in enumerate(zip(tasks, seeds, strict=True)):
                if i in known:
                    continue
                name = counter.names[i] if counter is not None else None
                offset = counter.offset if counter is not None else 0
                future = pool.submit(_call, task_fn, task, seed, offset + i, name)
                if bridge is not None:
                    future.add_done_callback(bridge.on_done(i))
                futures[i] = future
            reported = -1
            try:
                out = dict(known)
                for i, future in futures.items():
                    out[i] = future.result()
                    reported = i
                    if on_result is not None:
                        on_result(i, out[i])
                    if checkpoint is not None:
                        checkpoint()
                return [out[i] for i in range(len(tasks))]
            except BaseException:
                for future in futures.values():
                    future.cancel()
                if on_result is not None:
                    _report_finished(futures, reported, on_result)
                raise
    finally:
        if bridge is not None:
            bridge.close()


def _report_finished[R](
    futures: Mapping[int, Future[R]], reported: int, on_result: Callable[[int, R], None]
) -> None:
    """Hand ``on_result`` the tasks after ``reported`` that still finished:
    the workers complete what they hold before the pool closes, so that work
    is done and only its report is missing."""
    for i, future in futures.items():
        if i <= reported or future.cancelled():
            continue
        try:
            on_result(i, future.result())
        except BaseException as exc:  # the first error is the one to raise
            _log.debug("parallel.late_result_lost", task=i, error=str(exc))


@contextmanager
def pinned_thread_env(threads: int) -> Iterator[None]:
    """Set the unset ``_THREAD_ENV`` variables to ``threads`` while the
    pool spawns its workers (children inherit the environment; numpy reads
    it at import), then restore the parent's environment."""
    added = [v for v in _THREAD_ENV if v not in os.environ]
    for var in added:
        os.environ[var] = str(threads)
    try:
        yield
    finally:
        for var in added:
            os.environ.pop(var, None)


@contextmanager
def _blas_limit(threads: int) -> Iterator[None]:
    """Limit the already-loaded BLAS/OpenMP pools of this process to
    ``threads`` for the block, so the in-process path computes exactly
    like a worker (multi-threaded BLAS reductions can differ in the last
    bits). A no-op when ``threadpoolctl`` (a scikit-learn dependency) is
    missing."""
    try:
        from threadpoolctl import threadpool_limits
    except ImportError:  # pragma: no cover - installed with scikit-learn
        yield
        return
    with threadpool_limits(limits=threads):
        yield


def mark_worker() -> None:
    """Mark this process as a worker: :func:`run_tasks` never starts a pool
    in it (nested pools are forbidden, see the module doc)."""
    global _IN_WORKER
    _IN_WORKER = True


def _init_worker(setup: Callable[[Any], Any] | None, payload: Any, reports: Any = None) -> None:
    global _WORKER_STATE, _IN_WORKER, _WORKER_REPORTER
    _IN_WORKER = True
    if reports is not None:
        _WORKER_REPORTER = WorkerReporter(reports.put, min_interval=_REPORT_INTERVAL)
    _WORKER_STATE = setup(payload) if setup is not None else payload


def _call(
    task_fn: Callable[[Any, Any], Any],
    task: Any,
    seed: int | None,
    index: int = 0,
    name: str | None = None,
) -> Any:
    reporter = _WORKER_REPORTER
    if reporter is None or name is None:
        return _call_seeded(task_fn, _WORKER_STATE, task, seed)
    with tracking(reporter), step(f"task-{index}", name):
        return _call_seeded(task_fn, _WORKER_STATE, task, seed)


def _call_seeded(
    task_fn: Callable[[Any, Any], Any], state: Any, task: Any, seed: int | None
) -> Any:
    """``task_fn(state, task)``, with the global RNGs seeded from ``seed``
    for the call and restored after it (when ``seed`` is not None)."""
    if seed is None:
        return task_fn(state, task)
    py_state = random.getstate()
    np_state = np.random.get_state()
    random.seed(seed)
    np.random.seed(seed)
    try:
        return task_fn(state, task)
    finally:
        random.setstate(py_state)
        np.random.set_state(np_state)


# ---- progress across processes (docs/design/live-progress.md, section 3) ----

#: Seconds between a worker's progress batches (at most 4 per second).
_REPORT_INTERVAL = 0.25

#: The worker's reporter, set by ``_init_worker`` when the parent tracks
#: progress: tasks run under it, so their steps reach the parent.
_WORKER_REPORTER: WorkerReporter | None = None


class _Bridge:
    """The parent's side: a spawn-context queue the workers' reporters
    write to, a drain thread applying their batches under the counted step
    (each task's node is ``task-{i}`` there), and done callbacks that count
    finished tasks in any order."""

    def __init__(self, counter: _Counter, queue: Any) -> None:
        self._counter = counter
        self._queue = queue
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._drain, name="progress-drain", daemon=True)
        self._thread.start()

    @classmethod
    def open(cls, counter: _Counter) -> _Bridge:
        return cls(counter, multiprocessing.get_context("spawn").Queue())

    @property
    def queue(self) -> Any:
        return self._queue

    def on_done(self, index: int) -> Callable[[Future[Any]], None]:
        def done(future: Future[Any]) -> None:
            if future.cancelled():
                return
            try:
                if future.exception() is not None:
                    # the worker may have died before it could say so
                    key = self._counter.offset + index
                    name = self._counter.names[index]
                    self._counter.handle.apply([WorkerMessage(key, (), "failed", 0, None, name)])
                self._counter.handle.advance()
            except Exception as exc:  # progress never fails the run
                _log.warning("lab.progress.count_failed", error=str(exc))

        return done

    def _drain(self) -> None:
        while True:
            try:
                batch = self._queue.get(timeout=0.1)
            except queue_module.Empty:
                if self._stop.is_set():
                    return
                continue
            except (EOFError, OSError, ValueError):
                return
            try:
                self._counter.handle.apply(batch)
            except Exception as exc:  # progress never fails the run
                _log.warning("lab.progress.apply_failed", error=str(exc))

    def close(self) -> None:
        """After the pool shut down: apply what is left, then stop."""
        self._stop.set()
        self._thread.join(timeout=10)
        try:
            self._queue.close()
            self._queue.join_thread()
        except Exception:  # pragma: no cover - best effort
            pass


# ---- lake snapshots ---------------------------------------------------------


class LakeSnapshot:
    """A universe-scoped copy of a lake in a DuckDB file of its own, for
    worker processes to open read-only (see module doc).

    Holds every table a strategy may read, filtered to the universe (see
    ``lab.lake_copy``), plus the universe's bars at every interval up to
    ``end`` (all of them when ``end`` is None): in the file for a
    table-backed source, as Parquet partitions beside it for a Parquet
    one. Use as a context manager, or call :meth:`close`, which deletes
    the snapshot directory."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @classmethod
    def build(
        cls, source: DuckDBLake, universe: Sequence[str], *, end: date | None = None
    ) -> LakeSnapshot:
        tickers = list(universe)
        if not tickers:
            raise ValueError("a lake snapshot needs a non-empty universe")
        started = time.perf_counter()
        _sweep_stale_snapshots()
        directory = Path(tempfile.mkdtemp(prefix=_SNAPSHOT_PREFIX))
        snapshot = cls(directory / "snapshot.duckdb")
        try:
            with copy_universe_lake(source, tickers) as scoped:
                if isinstance(source.bar_store, ParquetBarStore):
                    # Workers read the universe's bar partitions directly:
                    # hard-linked (or copied) next to the snapshot file, so
                    # later writes to the source never reach the run.
                    scoped.export_database(snapshot.path, bar_backend="parquet")
                    source.bar_store.export_partitions(
                        snapshot.path.parent / "bars", tickers=tickers, end=end
                    )
                else:
                    _copy_bars(source, scoped, tickers, end)
                    scoped.export_database(snapshot.path)
        except BaseException:
            snapshot.close()
            raise
        _log.info(
            "lab.snapshot.built",
            tickers=len(tickers),
            end=str(end) if end is not None else None,
            seconds=round(time.perf_counter() - started, 3),
        )
        return snapshot

    def open(self) -> DuckDBLake:
        """A new read-only connection to the snapshot."""
        return DuckDBLake(self.path, read_only=True)

    def close(self) -> None:
        """Delete the snapshot directory. Retries briefly: on Windows a
        worker that just exited may release its handle a moment late."""
        directory = self.path.parent
        for attempt in range(20):
            if not directory.exists():
                return
            try:
                shutil.rmtree(directory)
                return
            except OSError:
                if attempt == 19:
                    _log.warning("lab.snapshot.cleanup_failed", path=str(directory))
                    return
                time.sleep(0.05 * (attempt + 1))

    def __enter__(self) -> LakeSnapshot:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


_SNAPSHOT_PREFIX = "stonks-snapshot-"
#: Snapshot directories older than this are leftovers of a killed run
#: (a live run's snapshot is younger than any lab run is long).
_STALE_SNAPSHOT_SECONDS = 86_400


def _sweep_stale_snapshots() -> None:
    """Delete snapshot directories a hard-killed run left in the temp dir.
    Best effort: one still open elsewhere is skipped."""
    cutoff = time.time() - _STALE_SNAPSHOT_SECONDS
    for directory in Path(tempfile.gettempdir()).glob(f"{_SNAPSHOT_PREFIX}*"):
        try:
            if directory.is_dir() and directory.stat().st_mtime < cutoff:
                shutil.rmtree(directory)
                _log.info("lab.snapshot.stale_removed", path=str(directory))
        except OSError:
            continue


def _copy_bars(
    source: DuckDBLake, target: DuckDBLake, tickers: list[str], end: date | None
) -> None:
    query = f"SELECT * FROM {bars_relation(source, tickers)} WHERE ticker = ANY(?)"
    params: list[Any] = [tickers]
    if end is not None:
        # bar timestamps are naive UTC; everything before the next midnight
        query += " AND timestamp < ?"
        params.append(end + timedelta(days=1))
    frame = source.con.execute(query, params).fetchdf()
    if frame.empty:
        return
    cols = ", ".join(f'"{c}"' for c in frame.columns)
    with registered(target.con, "_snapshot_bars", frame):
        target.con.execute(f"INSERT INTO bars ({cols}) SELECT {cols} FROM _snapshot_bars")


@dataclasses.dataclass(frozen=True)
class DatasetSpec:
    """A picklable stand-in for a dataset: the dataset with its lake
    detached, plus the snapshot file a worker reopens it on."""

    dataset: Any
    snapshot_path: Path

    def open(self) -> Any:
        """The dataset on a new read-only connection to the snapshot (the
        caller closes ``.lake``; worker processes keep it for life)."""
        lake = DuckDBLake(self.snapshot_path, read_only=True)
        lake.con.execute("SET threads = 1")
        return dataclasses.replace(self.dataset, lake=lake)


@contextmanager
def dataset_snapshot(dataset: Any, extra_tickers: Sequence[str] = ()) -> Iterator[Any]:
    """Yield what to ship to workers for ``dataset``: a :class:`DatasetSpec`
    over a fresh :class:`LakeSnapshot` (bars up to ``dataset.end``) when
    ``dataset`` is a dataclass holding a ``DuckDBLake``; ``dataset`` itself
    otherwise. The snapshot holds ``lab.dataset.data_tickers(dataset)``
    (universe, reference tickers, benchmark) plus ``extra_tickers`` (for
    example a strategy's ``data_tickers()``), so a pooled run reads the
    same data as the serial one (RS-01). The snapshot is deleted on exit,
    so leave the block only after the pool has shut down."""
    lake = getattr(dataset, "lake", None)
    if not (dataclasses.is_dataclass(dataset) and isinstance(lake, DuckDBLake)):
        yield dataset
        return
    from stonks.lab.dataset import data_tickers

    end = getattr(dataset, "end", None)
    tickers = data_tickers(dataset, extra_tickers)
    with LakeSnapshot.build(lake, tickers, end=end) as snapshot:
        yield DatasetSpec(dataclasses.replace(dataset, lake=None), snapshot.path)


# ---- handles ----------------------------------------------------------------


class PortableStrategy:
    """A strategy that can cross into a worker process (see module doc)."""

    def __init__(self, strategy: Strategy) -> None:
        self.strategy = strategy
        self._portable: tuple[type, dict[str, bytes]] | None = None

    def __getstate__(self) -> dict[str, Any]:
        if self._portable is None:
            tmp = Path(tempfile.mkdtemp(prefix="stonks-strategy-"))
            try:
                self.strategy.save(tmp)
                files = {
                    p.relative_to(tmp).as_posix(): p.read_bytes()
                    for p in sorted(tmp.rglob("*"))
                    if p.is_file()
                }
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
            self._portable = (type(self.strategy), files)
        return {"portable": self._portable}

    def __setstate__(self, state: dict[str, Any]) -> None:
        cls, files = state["portable"]
        tmp = Path(tempfile.mkdtemp(prefix="stonks-strategy-"))
        try:
            for rel, data in files.items():
                target = tmp / rel
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
            self.strategy = cls.load(tmp)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        self._portable = state["portable"]


class PortableLake:
    """A lake's ``universe`` tables (no ``bars``) that can cross into a
    worker process, where they become a private in-memory lake."""

    def __init__(self, lake: DuckDBLake, universe: Sequence[str]) -> None:
        if not universe:
            raise ValueError("PortableLake needs a non-empty universe")
        self.lake = lake
        self.universe = list(universe)
        self._owned = False
        self._frames: dict[str, pd.DataFrame] | None = None
        self._scratch: ScratchLake | None = None

    def scratch(self) -> ScratchLake:
        """The scratch lake for samples on modified bars (MCPT, vs_random,
        stress), built from this handle's lake on first use and kept until
        :meth:`close`: one per worker process, never pickled."""
        if self._scratch is None:
            self._scratch = ScratchLake(self.lake, self.universe)
        return self._scratch

    def close(self) -> None:
        """Close the scratch lake, and the lake if this handle built it
        (in a worker)."""
        if self._scratch is not None:
            self._scratch.close()
            self._scratch = None
        if self._owned:
            self.lake.close()

    def __getstate__(self) -> dict[str, Any]:
        if self._frames is None:
            with copy_universe_lake(self.lake, self.universe) as snapshot:
                self._frames = {
                    table: snapshot.con.execute(f'SELECT * FROM "{table}"').fetchdf()
                    for table in _base_tables(snapshot)
                }
            self._frames = {t: f for t, f in self._frames.items() if not f.empty}
        return {"universe": self.universe, "frames": self._frames}

    def __setstate__(self, state: dict[str, Any]) -> None:
        self.universe = state["universe"]
        self._frames = state["frames"]
        self._scratch = None
        lake = DuckDBLake(Path(":memory:"))
        try:
            lake.migrate()
            for table, frame in self._frames.items():
                cols = ", ".join(f'"{c}"' for c in frame.columns)
                with registered(lake.con, "_handle_src", frame):
                    lake.con.execute(
                        f'INSERT INTO "{table}" ({cols}) SELECT {cols} FROM _handle_src'
                    )
        except Exception:
            lake.close()
            raise
        self.lake = lake
        self._owned = True


def _base_tables(lake: DuckDBLake) -> list[str]:
    rows = lake.con.execute(
        "SELECT table_name FROM information_schema.tables"
        " WHERE table_schema = 'main' AND table_type = 'BASE TABLE' ORDER BY table_name"
    ).fetchall()
    return [r[0] for r in rows if r[0] not in {"schema_migrations", "lake_settings", "bars"}]
