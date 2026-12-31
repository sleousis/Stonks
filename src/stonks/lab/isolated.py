"""Run tasks that may never finish: one process per task, each with a time
limit (P49, REQ-STRAT-MODEL-17).

:func:`stonks.lab.parallel.run_tasks` shares one pool between all tasks,
so it cannot stop a single one: a worker stuck in a long computation holds
the whole run. :func:`run_isolated` starts a fresh ``spawn`` process per
task (at most ``max_workers`` at a time), gives it ``timeout`` seconds from
the moment its setup is done, and kills it past that. A task that raises,
passes its limit or dies comes back as a :class:`TaskFailure`, so the
others still run. Results come back in task order.

A process start costs a few seconds, so use this for long work (a model
fit), never for small tasks. As in the pool, ``task_fn`` and ``setup`` are
module-level functions, everything that crosses is picklable, nested pools
are off and BLAS runs on ``blas_threads``.
"""

from __future__ import annotations

import contextlib
import multiprocessing
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from multiprocessing.connection import Connection, wait
from typing import Any, Literal

from stonks.lab.parallel import mark_worker, pinned_thread_env
from stonks.logging import get_logger

__all__ = ["SETUP_SECONDS", "TaskFailure", "run_isolated"]

_log = get_logger("stonks.lab.isolated")

#: Seconds a process may take to start, import and run ``setup``.
SETUP_SECONDS = 300.0
#: How often the parent looks at its deadlines and the cancel check.
_POLL_SECONDS = 0.25


@dataclass(frozen=True)
class TaskFailure:
    """Why a task has no result."""

    #: ``timeout``: killed past its limit. ``crashed``: the process died.
    #: ``error``: the task raised.
    kind: Literal["timeout", "crashed", "error"]
    message: str


class _Running:
    def __init__(self, index: int, process: Any, conn: Connection, deadline: float) -> None:
        self.index = index
        self.process = process
        self.conn = conn
        self.deadline = deadline
        self.started = False

    def stop(self) -> None:
        if self.process.is_alive():
            self.process.kill()
        self.process.join(timeout=10)
        with contextlib.suppress(OSError):
            self.conn.close()


def run_isolated[T, R](
    task_fn: Callable[[Any, T], R],
    tasks: Sequence[T],
    *,
    setup: Callable[[Any], Any] | None = None,
    payload: Any = None,
    timeout: float,
    max_workers: int = 1,
    blas_threads: int = 1,
    checkpoint: Callable[[], None] | None = None,
    on_done: Callable[[int], None] | None = None,
) -> list[R | TaskFailure]:
    """``task_fn(setup(payload), task)`` per task, each in its own process
    (module doc). ``checkpoint`` runs a few times a second: whatever it
    raises kills every running task and propagates. ``on_done(i)`` runs
    here as each task ends, in any order."""
    results: list[R | TaskFailure | None] = [None] * len(tasks)
    waiting = list(range(len(tasks)))
    running: list[_Running] = []
    ctx = multiprocessing.get_context("spawn")
    try:
        while waiting or running:
            if checkpoint is not None:
                checkpoint()
            while waiting and len(running) < max(1, max_workers):
                index = waiting.pop(0)
                running.append(
                    _start(ctx, index, task_fn, tasks[index], setup, payload, blas_threads)
                )
            wait([r.conn for r in running], timeout=_POLL_SECONDS)
            for run in list(running):
                outcome = _poll(run, timeout)
                if outcome is None:
                    continue
                running.remove(run)
                run.stop()
                results[run.index] = outcome[0]
                if on_done is not None:
                    on_done(run.index)
    finally:
        for run in running:
            run.stop()
    return results  # type: ignore[return-value]


def _start(
    ctx: Any,
    index: int,
    task_fn: Callable[[Any, Any], Any],
    task: Any,
    setup: Callable[[Any], Any] | None,
    payload: Any,
    blas_threads: int,
) -> _Running:
    here, there = ctx.Pipe(duplex=False)
    # daemon: it ends with this process at a clean exit, and the parent
    # watch of ``mark_worker`` ends it when this process dies
    process = ctx.Process(target=_child, args=(there, task_fn, task, setup, payload), daemon=True)
    with pinned_thread_env(blas_threads):
        process.start()
    there.close()  # so a dead child reads as end of file here
    return _Running(index, process, here, time.monotonic() + SETUP_SECONDS)


def _poll(run: _Running, timeout: float) -> tuple[Any] | None:
    """``(outcome,)`` when the task ended, else ``None``."""
    try:
        while run.conn.poll():
            tag, value = run.conn.recv()
            if tag == "started":
                run.started = True
                run.deadline = time.monotonic() + timeout
            elif tag == "ok":
                return (value,)
            else:
                return (TaskFailure("error", str(value)),)
    except (EOFError, OSError):
        run.process.join(timeout=10)
        code = run.process.exitcode
        _log.warning("lab.isolated.crashed", task=run.index, exitcode=code)
        return (TaskFailure("crashed", f"the process stopped (exit code {code})"),)
    if time.monotonic() < run.deadline:
        return None
    _log.warning("lab.isolated.timeout", task=run.index, started=run.started)
    if not run.started:
        return (TaskFailure("crashed", f"the process did not start in {SETUP_SECONDS:g} s"),)
    return (TaskFailure("timeout", f"timed out after {timeout:g} s"),)


def _child(
    conn: Connection,
    task_fn: Callable[[Any, Any], Any],
    task: Any,
    setup: Callable[[Any], Any] | None,
    payload: Any,
) -> None:
    mark_worker()
    try:
        state = setup(payload) if setup is not None else payload
        conn.send(("started", None))
        result = task_fn(state, task)
        conn.send(("ok", result))
    except Exception as exc:
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    finally:
        conn.close()
