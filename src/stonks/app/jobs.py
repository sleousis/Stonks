"""Background jobs: a SQLite-backed store plus a small in-process runner.

Long operations (backtests, lab runs, ingest, production ticks) are
submitted as jobs so transports can return immediately and poll or stream
status. Every job is a row in the ``jobs`` table (state migration 003); the
row is the source of truth, the runner only holds futures for waiting.

Concurrency model
-----------------
- **Lanes.** Unlocked jobs (backtests, lab runs) share a general
  :class:`~stonks.app.job_lanes.GeneralPool` of ``max_workers``. A job that
  only waits for another one lends its worker out meanwhile
  (:meth:`JobRunner.without_worker`), so it never keeps others waiting.
  Every lock name (``"lake_write"`` for ingests, ``"tick"`` for ticks) gets
  its own single-worker executor, so jobs sharing a lock run one at a time
  *without* occupying a general worker while they wait, and a tick never
  waits behind ingests or long lab runs. Work goes on in at most
  ``max_workers + number of lock names`` threads at once. A lock lane is a
  :class:`~stonks.app.job_lanes.PriorityLane`: work submitted with
  ``priority=True`` (the scheduled price ingest) starts before older
  waiting work on the same lane (REQ-OPS-SCHED-20).
- **Queue position.** A queued job this process runs reads its place in
  its lane's queue (``Job.queue_position``, 1 is next), trading work first
  then oldest first (REQ-API-JOBS-7).
- **DuckDB**: a ``DuckDBPyConnection`` must not be shared across threads,
  but several connections to the same database file in one process are
  fine — DuckDB keeps one database instance per path per process and each
  ``duckdb.connect(path)`` opens a new connection onto it with MVCC
  isolation. So handlers never receive a connection: each one opens its
  own ``DuckDBLake`` inside its worker thread and closes it when done.
  Concurrent writers to the same rows would hit DuckDB's optimistic
  write-write conflict errors, which is why lake writers share the
  ``lake_write`` lane. Only one *process* can hold the lake read-write, so
  the CLI cannot write the lake while ``stonks serve`` is running.
- **SQLite**: every store call opens a short-lived connection (WAL mode,
  sqlite3's default 5 s busy timeout); status transitions are single
  guarded ``UPDATE ... WHERE status = ?`` statements, so they are atomic
  without an in-process lock. Claim and finish writes that still hit a
  SQLite error are retried with back-off; if the final write keeps failing
  the error is logged, the row stays non-terminal and the runner stops
  tracking it (:meth:`JobRunner.is_tracked`), which is what ends event
  streams and :meth:`JobRunner.wait`.
- A handler that raises marks its job ``failed``; jobs still ``queued`` or
  ``running`` when the process died are marked ``failed`` by
  :meth:`JobStore.recover_interrupted` at the next startup.
- **Cancellation.** A ``queued`` job can always be cancelled (it never
  runs). A ``running`` job can be cancelled only when its kind was
  registered ``cancellable`` (lab runs, backtests, sweeps, ingests): cancellation is
  cooperative — the handler checks :meth:`JobContext.check_cancelled`
  between tuning trials and survival tests, and the runner binds that check
  for :func:`stonks.core.cancel.checkpoint`, which the backtest bar loop
  calls on every bar. A handler may also name calls to make on cancel
  (:meth:`JobContext.interrupting`, the lab run's ``lake.interrupt``), so
  one long lake query cannot hold the worker; whatever the interrupted call
  raises then ends the job ``cancelled``. Ticks are never interrupted
  mid-way (a half-applied tick is worse than a finished one). An ingest
  stops between tickers, once the one in flight is stored.
- **Memory guard** (``app/memory_guard.py``). When the process's private
  memory outside DuckDB's cache passes ``[jobs]`` limit, :meth:`JobRunner.abort_research` stops
  every running cancellable research job the same way; each ends
  ``failed`` with a plain sentence (:meth:`JobContext.request_abort`).
  While the guard reads memory short, queued research jobs wait in the
  queue and start once it is not (REQ-LEAD-RANK-20).
- **Shutdown** cancels queued jobs and asks cancellable running jobs to
  stop; other running jobs finish. See :meth:`JobRunner.shutdown` for why
  ``wait=False`` does not make the process exit earlier.
- **Progress** (docs/design/live-progress.md). Every handler runs with its
  context's :class:`~stonks.core.progress.ProgressTracker` bound as the
  ambient tracker, so code anywhere below it reports with
  :func:`~stonks.core.progress.step`. One :class:`ProgressWriter` thread
  stores each running job's tree at most every ``progress_interval``
  seconds, and a heartbeat (``alive_at``) every ``heartbeat_seconds`` even
  when nothing moved. A failed progress write is logged and never fails the
  job. ``finish`` stores the frozen tree in the same ``UPDATE``.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
import time
import traceback
import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from concurrent.futures import Future
from concurrent.futures import TimeoutError as FutureTimeout
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel

from stonks.app.errors import AppError, BusyError, ConflictError, NotFoundError, ValidationError
from stonks.app.job_lanes import PRIORITY_NORMAL, PRIORITY_TRADING, GeneralPool, PriorityLane
from stonks.app.pagination import CursorPage, Keyset, and_where
from stonks.app.serialize import UtcDatetime, to_jsonable
from stonks.core.cancel import Cancelled, cancellation
from stonks.core.progress import (
    ProgressTracker,
    StepHandle,
    freeze_snapshot,
    parse_document,
    progress_sentence,
    step,
    tracking,
)
from stonks.core.resources import WORKERS_LOST_MESSAGE, WorkersLost
from stonks.ingest.redact import format_exception, redact_secrets
from stonks.lab.offload.executor import InProcessLabExecutor, LabExecutor
from stonks.lab.offload.queue import WORKER_EXECUTOR
from stonks.logging import get_logger
from stonks.store.failures import storage_failure
from stonks.store.state import SqliteState

#: The closed set of job states (REQ-API-JOBS-10). ``interrupted``: the
#: server stopped before the job ended. It is stored as ``failed`` with
#: ``interrupted_at`` set (state migration 102) and read as its own state.
JobStatus = Literal["queued", "running", "succeeded", "failed", "cancelled", "interrupted"]
#: What a running job does when the app prepares to restart
#: (docs/design/auto-deploy.md section 12.2, REQ-OPS-CD-46):
#: ``wait`` runs to its end and the drain waits for it; ``checkpoint`` stops
#: at its next safe point, records a cursor and resumes from it after the
#: start; ``rerun`` is short and idempotent: it is parked and run again.
RestartPolicy = Literal["wait", "checkpoint", "rerun"]
#: Why a queued job has not started (REQ-LAB-PAR-7): ``queue``, other jobs
#: are ahead of it in its lane; ``lab_worker``, it waits for a lab worker
#: process; ``own_limit``, its owner already runs as many lab jobs as the
#: fairness cap allows; ``memory``, the server is short of memory and holds
#: research back; ``restart``, it was asked for while the app prepared to
#: restart, or parked for one, and starts after it.
WaitReason = Literal["queue", "lab_worker", "own_limit", "memory", "restart"]
RESTART_POLICIES: tuple[str, ...] = ("wait", "checkpoint", "rerun")
TERMINAL_STATUSES: frozenset[str] = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

#: What everyone reads when a job stopped on an unexpected exception. The
#: exception itself is kept in ``Job.error_detail`` for admins.
JOB_CRASH_MESSAGE = (
    "The job stopped because of a problem on our side. Try again. "
    "If it happens again, ask an admin to look at the details."
)

_log = get_logger("stonks.app.jobs")

StepStatus = Literal["pending", "running", "done", "failed", "cancelled", "skipped"]

#: What a job says while a cancel it was asked for is on its way.
CANCEL_REQUESTED_MESSAGE = "cancellation requested"
#: At most one progress write per job per this many seconds (performance
#: plan row 2). Each write takes the state write lock, and a busy job
#: wrote twice a second before.
PROGRESS_WRITE_SECONDS = 1.0

#: A running cancellable job whose progress has not moved for this long
#: reads as stalled (``Job.stalled_since``) unless the app sets its own
#: limit (``[production.health] stalled_lab_job_minutes``, REQ-LAB-RUN-13).
DEFAULT_STALL_SECONDS = 30 * 60.0


class ProgressStep(BaseModel):
    """One running step on the active path (task, step, sub-step, ...)."""

    key: str
    label: str
    status: StepStatus = "running"
    done: int = 0
    #: Units planned; ``null`` when the step cannot count.
    total: int | None = None
    #: Singular noun for a unit ("trial", "fold", "ticker").
    unit: str | None = None
    detail: str | None = None
    fraction: float = 0.0
    #: Seconds left in this step, once known (counted steps only).
    eta_seconds: float | None = None
    started_at: UtcDatetime | None = None


class ProgressNode(BaseModel):
    """A step of a job's progress tree, with its children in plan order."""

    key: str
    label: str
    status: StepStatus
    done: int = 0
    total: int | None = None
    unit: str | None = None
    #: Share of the parent's work relative to its siblings.
    weight: float = 1.0
    #: Rolled-up completion, 0 to 1.
    fraction: float = 0.0
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    #: Last time this step or one below it moved.
    updated_at: UtcDatetime | None = None
    eta_seconds: float | None = None
    detail: str | None = None
    #: Finished children left out of ``children`` to keep the tree small.
    hidden_done: int = 0
    children: list[ProgressNode] = []


class JobProgress(BaseModel):
    """A job's progress tree (docs/design/live-progress.md, section 2.1)."""

    version: int = 1
    #: The job itself; its children are the stages.
    root: ProgressNode
    fraction: float = 0.0
    #: Overall seconds left, once known.
    eta_seconds: float | None = None
    #: ``step``: from counted units; ``rough``: elapsed time over fraction.
    eta_basis: Literal["step", "rough"] | None = None
    #: The running steps from the first stage down to the deepest one.
    active_path: list[ProgressStep] = []
    #: Last change anywhere in the tree.
    updated_at: UtcDatetime | None = None
    #: Last heartbeat of the process running the job, moved or not.
    alive_at: UtcDatetime | None = None


class Job(BaseModel):
    id: str
    kind: str
    params: dict[str, Any]
    status: JobStatus
    progress: float
    message: str | None = None
    #: Untyped here (it depends on ``kind``); each kind has a typed
    #: ``.../{job_id}/result`` route, e.g. ``GET /api/lab/backtests/{id}/result``.
    #: Always ``null`` in lists: read it with ``GET /api/jobs/{id}``.
    result: Any = None
    #: The job stored a result, in lists too.
    has_result: bool = False
    error: str | None = None
    #: The raw error of a crashed job (``"TypeError: ..."``), for admins
    #: only: other callers get ``null`` and read the plain ``error``.
    error_detail: str | None = None
    created_at: UtcDatetime
    started_at: UtcDatetime | None = None
    finished_at: UtcDatetime | None = None
    #: Who queued it (``null`` for the scheduler and other services). Only
    #: the owner and admins see a job.
    owner_id: str | None = None
    #: The whole progress tree: on single reads and events, ``null`` in
    #: lists and for jobs that never reported.
    progress_tree: JobProgress | None = None
    #: The running steps, task first (the tree's active path), on every read.
    steps: list[ProgressStep] = []
    #: Overall seconds left, once known.
    eta_seconds: float | None = None
    #: Last change of the progress tree.
    updated_at: UtcDatetime | None = None
    #: Last heartbeat of the process running the job.
    alive_at: UtcDatetime | None = None
    #: True when a cancel would be accepted now: a queued job, or a running
    #: job of a cancellable kind (lab runs). Cancelling ops kinds still
    #: needs an admin.
    cancellable: bool = False
    #: A cancel was asked and the job has not stopped yet.
    cancel_requested: bool = False
    #: Set on a running, cancellable job whose progress has not moved for
    #: the stall limit (``[production.health] stalled_lab_job_minutes``,
    #: P49): when it last moved. ``eta_seconds`` is then ``null``.
    stalled_since: UtcDatetime | None = None
    #: The step a stalled job is in, in words ("Robustness tests:
    #: Out-of-sample test, Simulating: 0 of 14 days").
    stalled_step: str | None = None
    #: The server's clock at this read, to count "updated N s ago" against.
    server_time: UtcDatetime | None = None
    #: Asked for while the app prepared to restart: it starts after the
    #: restart ("Starts after the update"). The job is ``queued``.
    held: bool = False
    #: Stopped at a safe point for a restart; it continues by itself from
    #: where it stopped. The job is ``queued``.
    parked: bool = False
    #: A queued job's place in its lane's queue (1 starts next), trading
    #: work first, then oldest first. ``null`` once it runs, for held or
    #: parked jobs (REQ-API-JOBS-7). A job for a lab worker counts the
    #: worker jobs queued before it.
    queue_position: int | None = None
    #: Why a queued job waits (REQ-LAB-PAR-7, :data:`WaitReason`); ``null``
    #: once it runs or when the reason is not known.
    wait_reason: WaitReason | None = None

    @property
    def is_terminal(self) -> bool:
        return self.status in TERMINAL_STATUSES


@dataclass(frozen=True)
class StalledJob:
    job: Job
    #: When it last started running or changed its progress or message.
    last_progress_at: datetime


class JobExpired(NotFoundError):
    """404 ``job_expired``: the job finished more than ``[api]
    job_retention_days`` ago and was deleted (REQ-API-JOBS-13)."""

    code = "job_expired"

    def __init__(self, job_id: str) -> None:
        super().__init__(f"job {job_id!r} finished long ago and its record was deleted")


#: Jobs newest first, ending in a unique key (REQ-API-LIST-9).
_JOB_KEYS = Keyset("created_at", "rowid")

#: What a list reads: every column but the two that can be megabytes, the
#: stored result and the cursor of a parked job. A new column goes here too.
LIST_COLUMNS = (
    "id",
    "kind",
    "params_json",
    "status",
    "progress",
    "progress_message",
    "error",
    "created_at",
    "started_at",
    "finished_at",
    "owner_id",
    "executor",
    "worker_id",
    "heartbeat_at",
    "cancel_requested_at",
    "error_detail",
    "progress_json",
    "progress_at",
    "priority",
    "held_at",
    "parked_at",
    "interrupted_at",
)


class JobAlreadyFinished(ConflictError):
    """409 ``already_finished``: the job ended, so there is nothing to
    cancel. The job is left as it was (REQ-API-JOBS-12)."""

    code = "already_finished"

    def __init__(self, job_id: str, status: str) -> None:
        super().__init__(f"job {job_id} already finished ({status})")


class JobStore:
    """CRUD + guarded status transitions over the ``jobs`` table."""

    def __init__(self, state_path: str | Path) -> None:
        self._path = Path(state_path)
        #: Whether a running job of a kind can be cancelled; the job runner
        #: that owns this store sets it, so reads fill ``Job.cancellable``.
        self.cancellable_kind: Callable[[str], bool] | None = None
        #: Seconds without progress after which a running cancellable job
        #: reads as stalled (``Job.stalled_since``); the app reads it from
        #: its settings on every read.
        self.stall_after_seconds: Callable[[], float] = lambda: DEFAULT_STALL_SECONDS
        #: A queued job's place in its lane's queue, or ``None``; the job
        #: runner that owns this store sets it (``Job.queue_position``).
        self.queue_position: Callable[[str], int | None] | None = None
        #: Why a queued job this process runs waits, or ``None``; the job
        #: runner sets it (``Job.wait_reason``).
        self.wait_reason: Callable[[str], WaitReason | None] | None = None
        #: Called with a job's id once :meth:`finish` moved it to its end;
        #: the job runner sets it (:meth:`JobRunner.add_finish_listener`).
        self.on_finish: Callable[[str], None] | None = None
        #: The live progress document of a job this process runs, or
        #: ``None``; the job runner sets it. A read of one job takes it over
        #: the stored row, so the console sees a change before the row's
        #: once-a-second write (REQ-LAB-PERF-3).
        self.live_progress: Callable[[str], dict[str, Any] | None] | None = None

    def _state(self) -> SqliteState:
        # Job rows are background bookkeeping (status, progress,
        # heartbeats): NORMAL sync, never the ledger (performance plan row 2).
        return SqliteState(self._path, durability="normal")

    # ---- writes ------------------------------------------------------------

    def create(
        self,
        kind: str,
        params: dict[str, Any],
        *,
        owner_id: str | None = None,
        executor: str = "local",
        held: bool = False,
        priority: int = PRIORITY_NORMAL,
    ) -> Job:
        """A new ``queued`` row. ``executor="worker"`` leaves it for a lab
        worker process (roadmap 14.9, ``stonks.lab.offload``). ``held``: asked
        for while the app drains; it starts after the restart. ``priority``:
        its rank in its lane, kept for that start."""
        job_id = f"job_{uuid.uuid4().hex}"
        now = _now()
        with self._state() as s:
            s.execute(
                "INSERT INTO jobs (id, kind, params_json, status, progress, created_at, owner_id,"
                " executor, held_at, priority) VALUES (?, ?, ?, 'queued', 0, ?, ?, ?, ?, ?)",
                [
                    job_id,
                    kind,
                    json.dumps(to_jsonable(params), sort_keys=True),
                    now,
                    owner_id,
                    executor,
                    now if held else None,
                    priority,
                ],
            )
        return self.get(job_id)

    def park(self, job_id: str, resume: Any = None) -> bool:
        """A running job stopped at a safe point for a restart: back to
        ``queued`` with its cursor, to resume after the start (CD-48)."""
        resume_json = None if resume is None else json.dumps(to_jsonable(resume), allow_nan=False)
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET status='queued', parked_at=?, resume_json=?, "
                "cancel_requested_at=NULL WHERE id=? AND status='running'",
                [_now(), resume_json, job_id],
            )
            return cur.rowcount == 1

    def hold_queued(self, job_ids: Iterable[str]) -> int:
        """Mark queued jobs held now (they never started before the restart),
        also one an earlier drain held: each drain lists what it holds."""
        ids = list(job_ids)
        if not ids:
            return 0
        marks = ", ".join("?" * len(ids))
        with self._state() as s:
            cur = s.execute(
                f"UPDATE jobs SET held_at=? WHERE status='queued' AND id IN ({marks})",
                [_now(), *ids],
            )
            return cur.rowcount

    def resume_of(self, job_id: str) -> Any:
        """The cursor a parked job left, or ``None``."""
        with self._state() as s:
            rows = s.sql("SELECT resume_json FROM jobs WHERE id=?", [job_id])
        if not rows or rows[0]["resume_json"] is None:
            return None
        return json.loads(rows[0]["resume_json"])

    def priority_of(self, job_id: str) -> int:
        """The lane rank ``job_id`` was submitted with."""
        with self._state() as s:
            rows = s.sql("SELECT priority FROM jobs WHERE id=?", [job_id])
        return int(rows[0]["priority"]) if rows else PRIORITY_NORMAL

    def queued_local(self) -> list[Job]:
        """Every ``queued`` job this process runs, oldest first: held and
        parked jobs and those that were waiting for a worker at the last
        stop."""
        with self._state() as s:
            rows = s.sql(
                "SELECT * FROM jobs WHERE status='queued' AND executor='local' "
                "ORDER BY created_at, rowid"
            )
        return [self._job(r) for r in rows]

    def adopt(
        self,
        job_id: str,
        kind: str,
        params: dict[str, Any],
        *,
        owner_id: str | None,
        created_at: datetime,
    ) -> Job:
        """A ``running`` copy of a job claimed on another server, under its
        own id: a remote lab worker runs it here through
        :meth:`JobRunner.run_claimed` and reports the outcome back."""
        now = _now()
        with self._state() as s:
            s.execute(
                "INSERT INTO jobs (id, kind, params_json, status, progress, created_at,"
                " started_at, owner_id) VALUES (?, ?, ?, 'running', 0, ?, ?, ?)",
                [
                    job_id,
                    kind,
                    json.dumps(to_jsonable(params), sort_keys=True),
                    created_at.astimezone(UTC).isoformat(timespec="microseconds"),
                    now,
                    owner_id,
                ],
            )
        return self.get(job_id)

    def claim(self, job_id: str) -> bool:
        """``queued`` → ``running``; False when the job was cancelled first."""
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET status='running', started_at=? WHERE id=? AND status='queued'",
                [_now(), job_id],
            )
            return cur.rowcount == 1

    def set_progress(self, job_id: str, progress: float, message: str | None = None) -> None:
        clamped = min(1.0, max(0.0, float(progress)))
        with self._state() as s:
            s.execute(
                "UPDATE jobs SET progress=?, progress_message=? WHERE id=? AND status='running'",
                [clamped, message, job_id],
            )

    def write_progress(
        self, job_id: str, progress: float, message: str | None, progress_json: str | None
    ) -> bool:
        """Store a running job's progress tree with the old fraction and
        message columns. A message set by a cancel request is kept. False
        when the job is no longer running (nothing written)."""
        clamped = min(1.0, max(0.0, float(progress)))
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET progress=?, "
                "progress_message=CASE WHEN cancel_requested_at IS NULL THEN ? "
                "ELSE progress_message END, progress_json=? "
                "WHERE id=? AND status='running'",
                [clamped, message, progress_json, job_id],
            )
            return cur.rowcount == 1

    def request_cancel(self, job_id: str, message: str = CANCEL_REQUESTED_MESSAGE) -> bool:
        """Flag a running job's cancel (``Job.cancel_requested``) and say so
        in its message; later progress writes keep that message."""
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET cancel_requested_at=COALESCE(cancel_requested_at, ?), "
                "progress_message=? WHERE id=? AND status='running'",
                [_now(), message, job_id],
            )
            return cur.rowcount == 1

    def finish(
        self,
        job_id: str,
        status: Literal["succeeded", "failed", "cancelled"],
        *,
        result: Any = None,
        error: str | None = None,
        error_detail: str | None = None,
        progress_json: str | None = None,
    ) -> None:
        """Move a queued or running job to ``status``. ``progress_json`` is
        the frozen progress tree, stored in the same ``UPDATE``; without one
        the stored tree stays, and reads close it."""
        result_json = None if result is None else json.dumps(to_jsonable(result), allow_nan=False)
        progress_sql = ", progress=1" if status == "succeeded" else ""
        with self._state() as s:
            moved = s.execute(
                "UPDATE jobs SET status=?, result_json=?, error=?, error_detail=?, "
                "progress_json=COALESCE(?, progress_json), "
                f"finished_at=?{progress_sql} WHERE id=? AND status IN ('queued', 'running')",
                [status, result_json, error, error_detail, progress_json, _now(), job_id],
            ).rowcount
        hook = self.on_finish
        if moved and hook is not None:
            try:
                hook(job_id)
            except Exception as exc:  # a listener never fails the finish write
                _log.warning("job.finish_listener_failed", job_id=job_id, error=str(exc))

    def cancel(self, job_id: str) -> Job:
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET status='cancelled', finished_at=? WHERE id=? AND status='queued'",
                [_now(), job_id],
            )
            changed = cur.rowcount == 1
        job = self.get(job_id)
        if not changed:
            if job.status == "running":
                raise ConflictError(f"job {job_id} is running and cannot be cancelled")
            if job.status == "cancelled":
                return job  # a second cancel is a no-op (REQ-API-JOBS-12)
            raise JobAlreadyFinished(job_id, job.status)
        return job

    def interrupt_running(self, why: str) -> int:
        """End every job this process still runs as ``interrupted`` with
        ``why`` (Windows ending the session, REQ-OPS-CD-61), so the next
        start does not take it for a crash. Worker jobs are left alone."""
        now = _now()
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET status='failed', finished_at=?, interrupted_at=?, error=? "
                "WHERE status = 'running' AND executor = 'local'",
                [now, now, why],
            )
            return cur.rowcount

    def recover_interrupted(self, keep_queued: Callable[[str], bool] | None = None) -> int:
        """Mark jobs left ``running`` by a dead process as ``interrupted`` (a
        real crash). Worker jobs are left alone: a lab worker owns them (it fails
        its own lost jobs through the heartbeat lease).

        ``queued`` jobs (held, parked or waiting for a worker) are kept when
        ``keep_queued(kind)`` says so, and start again after the start
        (REQ-OPS-CD-57); without ``keep_queued`` they end ``interrupted`` too."""
        now = _now()
        with self._state() as s:
            cur = s.execute(
                "UPDATE jobs SET status='failed', finished_at=?, interrupted_at=?, "
                "error='interrupted: the server stopped before the job finished' "
                "WHERE status = 'running' AND executor = 'local'",
                [now, now],
            )
            count = cur.rowcount
            rows = s.sql("SELECT id, kind FROM jobs WHERE status='queued' AND executor='local'")
            drop = [r["id"] for r in rows if keep_queued is None or not keep_queued(r["kind"])]
            for job_id in drop:
                s.execute(
                    "UPDATE jobs SET status='failed', finished_at=?, interrupted_at=?, "
                    "error='interrupted: the server restarted before the job started' "
                    "WHERE id=? AND status='queued'",
                    [now, now, job_id],
                )
            return count + len(drop)

    # ---- reads -------------------------------------------------------------

    def get(self, job_id: str) -> Job:
        # Before the row: a job that ends in between stored its last progress
        # first, so the row read after that is never older than what was live.
        live = self._live_doc(job_id)
        with self._state() as s:
            rows = s.sql("SELECT * FROM jobs WHERE id=?", [job_id])
            pruned = not rows and bool(s.sql("SELECT 1 FROM pruned_jobs WHERE id=?", [job_id]))
        if pruned:
            raise JobExpired(job_id)
        if not rows:
            raise NotFoundError(f"no job with id {job_id!r}")
        return self._job(rows[0], tree=True, live=live)

    def latest_of_draft(
        self,
        draft_id: str,
        kinds: Iterable[str],
        *,
        owner_id: str | None = None,
        succeeded: bool = False,
    ) -> Job | None:
        """The newest job of ``kinds`` queued for a Studio draft (its params
        carry the ``draft_id``), whatever its status unless ``succeeded``;
        ``None`` when there is none or it was pruned. ``owner_id`` keeps to
        that person's jobs."""
        wanted = sorted(set(kinds))
        marks = ", ".join("?" * len(wanted))
        mine, owner = (" AND owner_id = ?", [owner_id]) if owner_id is not None else ("", [])
        done = " AND status = 'succeeded'" if succeeded else ""
        with self._state() as s:
            rows = s.sql(
                f"SELECT * FROM jobs WHERE kind IN ({marks}){mine}{done}"
                " AND json_extract(params_json, '$.draft_id') = ?"
                " ORDER BY created_at DESC, rowid DESC LIMIT 1",
                [*wanted, *owner, draft_id],
            )
        return self._job(rows[0]) if rows else None

    def prune(
        self,
        *,
        older_than: datetime,
        kinds: Iterable[str] | None = None,
        skip_kinds: Iterable[str] = (),
    ) -> int:
        """Delete finished jobs that ended before ``older_than`` and remember
        their ids (404 ``job_expired``). Queued and running jobs stay.
        ``kinds`` limits it to those kinds, ``skip_kinds`` leaves those."""
        with self._state() as s:
            return prune_finished_jobs(s, older_than=older_than, kinds=kinds, skip_kinds=skip_kinds)

    def _job(self, row: Any, *, tree: bool = False, live: dict[str, Any] | None = None) -> Job:
        try:
            stall_after: float | None = float(self.stall_after_seconds())
        except Exception as exc:  # settings unreadable: no stall marks, never a failed read
            _log.warning("job.stall_limit_unreadable", error=str(exc))
            stall_after = None
        if live is not None and row["status"] == "running":
            row = self._with_live_progress(row, live)
        job = _row_to_job(
            row, tree=tree, cancellable_kind=self.cancellable_kind, stall_after=stall_after
        )
        if job.status != "queued":
            return job
        # one a lifted drain gave back to its lane waits like any other
        why = self.wait_reason if row["executor"] != WORKER_EXECUTOR else None
        if (job.held or job.parked) and not (why is not None and why(job.id)):
            job.wait_reason = "restart"
        elif row["executor"] == WORKER_EXECUTOR:
            job.wait_reason = "lab_worker"
            job.queue_position = self._worker_place(job.id)
        else:
            if self.queue_position is not None:
                job.queue_position = self.queue_position(job.id)
            if self.wait_reason is not None:
                job.wait_reason = self.wait_reason(job.id)
        return job

    def _live_doc(self, job_id: str) -> dict[str, Any] | None:
        """The in-memory progress of a job this process runs, else ``None``."""
        hook = self.live_progress
        if hook is None:
            return None
        try:
            return hook(job_id)
        except Exception as exc:  # a live read must never fail a job read
            _log.warning("job.live_progress_failed", job_id=job_id, error=str(exc))
            return None

    def _with_live_progress(self, row: Any, doc: dict[str, Any]) -> Any:
        """``row`` with ``doc``, the in-memory progress, in place of the
        stored one."""
        live = dict(row)
        live["progress"] = min(1.0, max(0.0, float(doc["fraction"])))
        if live.get("cancel_requested_at") is None:
            live["progress_message"] = progress_sentence(doc)
        live["progress_json"] = _dumps_progress(doc)
        return live

    def _worker_place(self, job_id: str) -> int | None:
        """A queued worker job's place among the queued worker jobs, oldest
        first, the order a lab worker claims them in."""
        with self._state() as s:
            rows = s.sql(
                "SELECT COUNT(*) FROM jobs q, jobs j WHERE j.id = ? AND q.executor = ?"
                " AND q.status = 'queued' AND q.held_at IS NULL AND q.parked_at IS NULL"
                " AND (q.created_at < j.created_at"
                " OR (q.created_at = j.created_at AND q.rowid <= j.rowid))",
                [job_id, WORKER_EXECUTOR],
            )
        place = int(rows[0][0]) if rows else 0
        return place or None

    def executor_of(self, job_id: str) -> str:
        """Who runs the job: ``"local"`` (this process) or ``"worker"``."""
        with self._state() as s:
            rows = s.sql("SELECT executor FROM jobs WHERE id=?", [job_id])
        if not rows:
            raise NotFoundError(f"no job with id {job_id!r}")
        return str(rows[0]["executor"])

    def pending(self, kinds: Iterable[str]) -> list[Job]:
        """Queued or running jobs of ``kinds``, oldest first."""
        wanted = sorted(set(kinds))
        if not wanted:
            return []
        marks = ", ".join("?" * len(wanted))
        with self._state() as s:
            rows = s.sql(
                f"SELECT * FROM jobs WHERE kind IN ({marks}) AND status IN ('queued', 'running')"
                " ORDER BY created_at, rowid",
                wanted,
            )
        return [self._job(r) for r in rows]

    def stalled(self, kinds: Iterable[str], *, since: datetime) -> list[StalledJob]:
        """Running jobs of ``kinds`` with no progress since ``since``
        (P49): neither started nor changed their progress or message after
        it. Oldest progress first."""
        wanted = sorted(set(kinds))
        if not wanted:
            return []
        marks = ", ".join("?" * len(wanted))
        with self._state() as s:
            rows = s.sql(
                "SELECT *, COALESCE(progress_at, started_at, created_at) AS last_progress_at "
                f"FROM jobs WHERE status = 'running' AND kind IN ({marks})",
                wanted,
            )
        cutoff = since.astimezone(UTC)
        found = [
            StalledJob(_row_to_job(r), datetime.fromisoformat(r["last_progress_at"])) for r in rows
        ]
        return sorted(
            (f for f in found if f.last_progress_at < cutoff), key=lambda f: f.last_progress_at
        )

    def crash_streak(self, kinds: Iterable[str], *, since: datetime) -> int:
        """How many of the newest finished jobs of ``kinds`` in a row
        crashed since ``since`` (a job that ended with a plain refusal, or
        well, ends the streak)."""
        names = sorted(kinds)
        marks = ", ".join("?" * len(names))
        with self._state() as s:
            rows = s.sql(
                f"SELECT status, error_detail FROM jobs WHERE kind IN ({marks})"
                " AND status IN ('succeeded', 'failed') AND finished_at >= ?"
                " ORDER BY finished_at DESC LIMIT 20",
                [*names, since.astimezone(UTC).isoformat(timespec="microseconds")],
            )
        streak = 0
        for row in rows:
            if row["status"] != "failed" or not row["error_detail"]:
                break
            streak += 1
        return streak

    def list(
        self,
        *,
        status: str | None = None,
        kind: str | None = None,
        owner_id: str | None = None,
        limit: int = 50,
        offset: int = 0,
        cursor: str | None = None,
    ) -> CursorPage[Job]:
        """Jobs newest first; ``cursor`` continues after a page's
        ``next_cursor`` (REQ-API-LIST-3). Without their results: a backtest's
        holds its whole equity curve and trade list. :meth:`get` has it."""
        where: list[str] = []
        params: list[Any] = []
        if owner_id is not None:
            where.append("owner_id = ?")
            params.append(owner_id)
        if status == "interrupted":
            where.append("status = 'failed' AND interrupted_at IS NOT NULL")
        elif status is not None:
            where.append("status = ?")
            params.append(status)
            if status == "failed":
                where.append("interrupted_at IS NULL")
        if kind is not None:
            where.append("kind = ?")
            params.append(kind)
        clause = f" WHERE {' AND '.join(where)}" if where else ""
        with self._state() as s:
            total = int(s.sql(f"SELECT COUNT(*) FROM jobs{clause}", params)[0][0])
            after, after_params = _JOB_KEYS.after(cursor)
            rows = s.sql(
                f"SELECT {', '.join(LIST_COLUMNS)}, result_json IS NOT NULL AS has_result,"
                f" rowid AS row_key FROM jobs{and_where(clause, after)}"
                f" ORDER BY {_JOB_KEYS.order_by} LIMIT ? OFFSET ?",
                [*params, *after_params, limit + 1, offset],
            )
        next_cursor = _JOB_KEYS.next_cursor(rows, ("created_at", "row_key"), limit)
        return CursorPage[Job](
            items=[self._job(r) for r in rows[:limit]],
            total=total,
            limit=limit,
            offset=offset,
            next_cursor=next_cursor,
        )


def prune_finished_jobs(
    s: SqliteState,
    *,
    older_than: datetime,
    kinds: Iterable[str] | None = None,
    skip_kinds: Iterable[str] = (),
    dry_run: bool = False,
) -> int:
    """Delete the finished jobs of ``s`` that ended before ``older_than``
    (of ``kinds`` when given, never of ``skip_kinds``) and remember their
    ids, so they answer 404 ``job_expired``. Their stored result and
    progress tree go with the row. Nothing else is touched: the trial
    ledger keeps every run (REQ-LAB-LEDG-9). Returns the count; a
    ``dry_run`` only counts."""
    cutoff = older_than.astimezone(UTC).isoformat(timespec="microseconds")
    where = (
        "status IN ('succeeded', 'failed', 'cancelled') AND COALESCE(finished_at, created_at) < ?"
    )
    params: list[Any] = [cutoff]
    if kinds is not None:
        wanted = sorted(set(kinds))
        if not wanted:
            return 0
        where += f" AND kind IN ({', '.join('?' for _ in wanted)})"
        params.extend(wanted)
    skipped = sorted(set(skip_kinds))
    if skipped:
        where += f" AND kind NOT IN ({', '.join('?' for _ in skipped)})"
        params.extend(skipped)
    now = _now()
    with s.transaction():
        ids = [r["id"] for r in s.sql(f"SELECT id FROM jobs WHERE {where}", params)]
        if dry_run:
            return len(ids)
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            marks = ", ".join("?" for _ in chunk)
            s.execute(f"DELETE FROM jobs WHERE id IN ({marks})", chunk)
            s.con.executemany(
                "INSERT OR IGNORE INTO pruned_jobs (id, pruned_at) VALUES (?, ?)",
                [(i, now) for i in chunk],
            )
    return len(ids)


class JobFailedWithResult(AppError):
    """Raised by a handler whose work ended but found nothing it was asked
    for: the job ends ``failed`` with this sentence and keeps ``result``, so
    a caller can still read the counts."""

    def __init__(self, message: str, result: Any) -> None:
        super().__init__(message)
        self.result = result


class JobParked(BaseException):  # a signal, not an error
    """Raised by a handler at a safe point once the app asked it to park for
    a restart (:attr:`JobContext.park_requested`). ``resume`` is the cursor
    the job continues from after the start (:attr:`JobContext.resume`)."""

    def __init__(self, resume: Any = None) -> None:
        super().__init__("parked for a restart")
        self.resume = resume


class JobCancelled(Cancelled):  # a signal, not an error
    """Raised by :meth:`JobContext.check_cancelled` once cancellation of a
    running job was requested; the runner records the job ``cancelled``.

    A ``BaseException`` (like ``KeyboardInterrupt``) on purpose: the tuners
    catch ``Exception`` per trial to keep going, and must not swallow it."""


@dataclass
class JobContext:
    """Handed to every handler: progress reporting and cooperative
    cancellation checkpoints."""

    job_id: str
    _store: JobStore
    _cancel: threading.Event = field(default_factory=threading.Event)
    #: The job's progress tree. The runner binds it as the ambient tracker
    #: around the handler, so :func:`stonks.core.progress.step` anywhere
    #: below reports into it.
    tracker: ProgressTracker = field(default_factory=ProgressTracker)
    #: Set while a :class:`ProgressWriter` stores this job's progress.
    _writer: ProgressWriter | None = field(default=None, repr=False)
    #: The app prepares to restart: stop at the next safe point and raise
    #: :class:`JobParked` with a cursor (REQ-OPS-CD-48).
    _park: threading.Event = field(default_factory=threading.Event)
    #: The cursor this job left when it was parked before a restart, or
    #: ``None`` for a fresh start.
    resume: Any = None
    #: What is stored as the next :attr:`resume` when the job parks through
    #: a cancel checkpoint (one that raises no :class:`JobParked` of its
    #: own). Starts as ``resume``, so a job parked twice never loses its
    #: place; a handler moves it on as it gets further.
    cursor: Any = None
    _whole: int = field(default=0, repr=False)
    _stop_after_whole: bool = field(default=False, repr=False)
    #: Past the point of no return: a lifted drain no longer takes it back.
    _parking: bool = field(default=False, repr=False)
    #: The row went back to ``queued`` with its cursor.
    parked: bool = False
    #: Taken off its worker before it started, because the app drains.
    held: bool = False
    #: Starts while the app drains (the backup a deploy takes).
    during_drain: bool = False
    #: Its rank in its lane (:mod:`stonks.app.job_lanes`).
    priority: int = PRIORITY_NORMAL
    #: Called by :meth:`request_cancel` (see :meth:`interrupting`).
    _interrupters: list[Callable[[], None]] = field(default_factory=list, repr=False)
    _interrupt_guard: threading.Lock = field(default_factory=threading.Lock, repr=False)
    #: Why the app stopped this job (the memory guard), or ``None`` for a
    #: plain cancel. A stopped job ends ``failed`` with this as its error.
    abort_reason: str | None = None
    #: What the job found so far, when a handler can say (a sweep's finished
    #: rows). Stored as the result of a job that is cancelled or stopped by
    #: the app; a job that succeeds stores what its handler returns.
    partial: Callable[[], Any] | None = None

    def __post_init__(self) -> None:
        if self.cursor is None:
            self.cursor = self.resume

    def progress(self, fraction: float, message: str | None = None) -> None:
        """The legacy call: the overall fraction is at least ``fraction``
        and ``message`` is the job's detail line. Best effort: a failed
        progress write never fails the job."""
        self.tracker.floor(fraction, message)
        if self._writer is not None:
            return  # the writer thread stores it
        try:
            self._store.set_progress(self.job_id, fraction, message)
        except Exception as exc:
            _log.warning("job.progress_write_failed", job_id=self.job_id, error=str(exc))

    def step(
        self,
        key: str,
        label: str | None = None,
        *,
        total: int | None = None,
        unit: str | None = None,
        weight: float | None = None,
        detail: str | None = None,
    ) -> Any:
        """``with ctx.step(...) as s:`` a child of the current step of this
        job's tracker (see :func:`stonks.core.progress.step`)."""
        return step(
            key,
            label,
            total=total,
            unit=unit,
            weight=weight,
            detail=detail,
            tracker=self.tracker,
        )

    @property
    def root(self) -> StepHandle:
        """The job's root step (plan the stages on it)."""
        return self.tracker.root

    def request_cancel(self) -> None:
        """Flag the cancel and run every :meth:`interrupting` callback, so
        a handler stuck in one long call (a lake query) stops now instead
        of at its next checkpoint (P49). A failing callback is logged."""
        self._cancel.set()
        with self._interrupt_guard:
            callbacks = list(self._interrupters)
        for callback in callbacks:
            try:
                callback()
            except Exception as exc:
                _log.warning("job.interrupt_failed", job_id=self.job_id, error=str(exc))

    def request_abort(self, reason: str) -> None:
        """Stop the job like a cancel, but end it ``failed`` with ``reason``
        (a plain sentence): the app stopped it, nobody asked to."""
        if self.abort_reason is None:
            self.abort_reason = reason
        self.request_cancel()

    @contextmanager
    def interrupting(self, callback: Callable[[], None]) -> Iterator[None]:
        """Within the block, a cancel also calls ``callback`` (for example
        ``lake.interrupt``); it runs at once when the cancel came first."""
        with self._interrupt_guard:
            self._interrupters.append(callback)
        try:
            if self._cancel.is_set():
                callback()
            yield
        finally:
            with self._interrupt_guard:
                self._interrupters.remove(callback)

    @property
    def cancel_requested(self) -> bool:
        return self._cancel.is_set()

    def check_cancelled(self) -> None:
        """Raise :class:`JobCancelled` when cancellation was requested.
        Long handlers call this at safe points (e.g. between tuning trials)."""
        if self._cancel.is_set():
            raise JobCancelled(f"job {self.job_id} was cancelled")

    def request_park(self, *, stop: bool = False) -> None:
        """Ask the job to park at its next safe point. ``stop``: its cancel
        checkpoints are its safe points too, so it also stops there, but
        never inside :meth:`whole_units` (a trial under way finishes)."""
        self._park.set()
        if not stop:
            return
        with self._interrupt_guard:
            if self._whole:
                self._stop_after_whole = True
                return
        self.request_cancel()

    @contextmanager
    def whole_units(self) -> Iterator[None]:
        """Within the block a park waits for :meth:`check_park`, so the unit
        under way (a tuning trial) finishes and is kept. A park asked
        meanwhile stops the job at its next checkpoint after the block."""
        with self._interrupt_guard:
            self._whole += 1
        try:
            yield
        finally:
            with self._interrupt_guard:
                self._whole -= 1
                stop = self._stop_after_whole and not self._whole
                if stop:
                    self._stop_after_whole = False
                    self._parking = True
        if stop:
            self.request_cancel()

    @property
    def park_requested(self) -> bool:
        return self._park.is_set()

    def withdraw_park(self) -> None:
        """The restart was called off: a job not stopped yet just goes on."""
        with self._interrupt_guard:
            if not self.cancel_requested and not self._parking:
                self._stop_after_whole = False
                self._park.clear()

    def check_park(self, cursor: Callable[[], Any]) -> None:
        """At a safe point: raise :class:`JobParked` with ``cursor()`` when
        the app asked this job to park for a restart."""
        with self._interrupt_guard:
            self._parking = self._parking or self._park.is_set()
        if self._parking:
            raise JobParked(cursor())


JobHandler = Callable[[dict[str, Any], JobContext], Any]
#: ``gate(kind, owner_id)``: may a queued job of ``kind`` start now?
StartGate = Callable[[str, str | None], bool]
#: ``gate(kind, owner_id)``: raises when the person may not queue ``kind`` now.
SubmitGate = Callable[[str, str | None], None]


@dataclass
class _Watch:
    ctx: JobContext
    version: int = -1
    last_write: float = float("-inf")
    last_beat: float = float("-inf")
    last_error_log: float = float("-inf")


class ProgressWriter:
    """Stores the progress of every running job of one runner.

    A daemon thread calls :meth:`tick` every ``interval`` seconds: each job
    whose tree changed since its last write is written (so at most one write
    per job per ``interval``), and each job not written for
    ``beat_seconds`` gets a heartbeat write that moves ``alive_at`` only. A
    failed write is logged at most once per ``error_log_seconds`` per job
    and tried again at the next tick; it never raises into the job."""

    def __init__(
        self,
        store: JobStore,
        *,
        interval: float = PROGRESS_WRITE_SECONDS,
        beat_seconds: float = 15.0,
        error_log_seconds: float = 60.0,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._store = store
        #: Called after every pass (the runner's time limit check).
        self.on_tick: Callable[[], None] | None = None
        self.interval = float(interval)
        self.beat_seconds = float(beat_seconds)
        self._error_log_seconds = float(error_log_seconds)
        self._monotonic = monotonic
        self._jobs: dict[str, _Watch] = {}
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._draining = False
        self._thread: threading.Thread | None = None

    def add(self, ctx: JobContext) -> None:
        ctx._writer = self
        with self._guard:
            self._jobs[ctx.job_id] = _Watch(ctx)

    def remove(self, job_id: str) -> None:
        with self._guard:
            watch = self._jobs.pop(job_id, None)
        if watch is not None:
            watch.ctx._writer = None

    def start(self) -> None:
        """Start the thread once (until :meth:`stop`)."""
        with self._guard:
            if self._thread is not None or self._stop.is_set():
                return
            self._thread = threading.Thread(
                target=self._loop, name="stonks-job-progress", daemon=True
            )
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=5)

    def drain(self) -> None:
        """End the thread once no job runs, without waiting for it. Running
        jobs keep their progress writes until they end."""
        with self._guard:
            self._draining = True

    def _drained(self) -> bool:
        """True when the thread may end. It is forgotten under the guard, so
        a job added right after gets a new one from :meth:`start`."""
        with self._guard:
            if not self._draining or self._jobs:
                return False
            self._thread = None
            return True

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            if self._drained():
                return
            self.tick()
            hook = self.on_tick
            if hook is not None:
                try:
                    hook()
                except Exception as exc:  # a check must never stop progress writes
                    _log.warning("job.progress_hook_failed", error=str(exc))

    def tick(self) -> None:
        """One pass over the running jobs (the thread's body; tests call it)."""
        with self._guard:
            watches = list(self._jobs.values())
        for watch in watches:
            now = self._monotonic()
            changed = watch.ctx.tracker.version != watch.version
            if (changed and now - watch.last_write >= self.interval - 1e-9) or (
                now - watch.last_beat >= self.beat_seconds - 1e-9
            ):
                self._write(watch, now)

    def live(self, job_id: str) -> dict[str, Any] | None:
        """The progress document of a running job of this runner, read from
        its tracker now; ``None`` when this runner does not run it."""
        with self._guard:
            watch = self._jobs.get(job_id)
        return None if watch is None else watch.ctx.tracker.snapshot()

    def flush(self, job_id: str) -> None:
        """Write one job now, whatever the throttle says."""
        with self._guard:
            watch = self._jobs.get(job_id)
        if watch is not None:
            self._write(watch, self._monotonic())

    def _write(self, watch: _Watch, now: float) -> None:
        ctx = watch.ctx
        try:
            tracker = ctx.tracker
            version = tracker.version
            tracker.beat()
            doc = tracker.snapshot()
            self._store.write_progress(
                ctx.job_id,
                float(doc["fraction"]),
                progress_sentence(doc),
                _dumps_progress(doc),
            )
        except Exception as exc:
            if now - watch.last_error_log >= self._error_log_seconds:
                watch.last_error_log = now
                _log.warning("job.progress_write_failed", job_id=ctx.job_id, error=str(exc))
            return
        watch.version = version
        watch.last_write = now
        watch.last_beat = now


@dataclass(frozen=True)
class _Registration:
    handler: JobHandler
    lock: str | None
    cancellable: bool
    operation: bool
    restart: RestartPolicy | None = None
    #: Kept and started again after a restart. Ticks are not: a late
    #: trading run is worse than none, and the scheduler catches up.
    requeue: bool = True
    #: The time limit stops it at a safe point (REQ-QUAL-RES-7).
    time_limited: bool = True
    #: Counts toward the per-person cap of heavy work (REQ-QUAL-RES-14).
    fair_share: bool = False
    #: A ``wait`` job that may park when the owner chose ``checkpoint``.
    parks: bool = True
    #: Called with the job and the actor after a cancel of this kind was
    #: accepted (the ingest's audit row, REQ-DATA-ING-15).
    on_cancel: Callable[[Job, str], None] | None = None


#: How long a short write waits for its lane before the caller gets a
#: conflict. A long holder that gives way (the in-app backfill stores a
#: bulk day in chunks) lets it in within one chunk.
LANE_WAIT_SECONDS = 60.0

#: Back-off between retries of a job-row write that hit a SQLite error
#: (typically ``database is locked`` past the 5 s busy timeout).
DEFAULT_RETRY_DELAYS: tuple[float, ...] = (0.1, 0.5, 2.0)


#: How often a job's last write is tried again after the retries above ran
#: out (a full disk, a lock held for minutes).
FINISH_RETRY_SECONDS = 30.0


class JobRunner:
    def __init__(
        self,
        store: JobStore,
        max_workers: int = 2,
        *,
        secrets: Callable[[], Iterable[str]] = tuple,
        retry_delays: Sequence[float] = DEFAULT_RETRY_DELAYS,
        lab_executor: LabExecutor | None = None,
        progress_interval: float = PROGRESS_WRITE_SECONDS,
        heartbeat_seconds: float = 15.0,
    ) -> None:
        """``max_workers`` bounds the general pool (unlocked jobs); every
        lock name gets one extra dedicated worker (see the module doc).
        ``secrets`` returns credential values scrubbed from every stored and
        logged job error (on top of generic ``token=...`` patterns).
        ``lab_executor`` decides which jobs a lab worker process runs
        instead (roadmap 14.9); the default runs everything here.
        ``progress_interval`` and ``heartbeat_seconds`` pace the progress
        writer (at most one write per job per interval, and a heartbeat
        while nothing moves). A read of a job this runner runs takes its
        live tracker, so a change reaches the console within 1 second
        whatever the interval (REQ-LAB-PERF-3,
        ``tests/unit/test_progress_latency.py``)."""
        self._store = store
        store.cancellable_kind = self._cancellable_kind
        store.queue_position = self.queue_position
        store.wait_reason = self.wait_reason
        store.on_finish = self._finished
        store.live_progress = lambda job_id: self._writer.live(job_id)
        #: Called with a job's id once it ended (:meth:`add_finish_listener`).
        self._finish_listeners: list[Callable[[str], None]] = []
        self._writer = ProgressWriter(
            store, interval=progress_interval, beat_seconds=heartbeat_seconds
        )
        self._lab_executor: LabExecutor = lab_executor or InProcessLabExecutor()
        self.secrets = secrets
        self._retry_delays = tuple(retry_delays)
        self._executor = GeneralPool(max_workers)
        self._lanes: dict[str, PriorityLane] = {}
        #: Jobs dispatched and not started yet: ``job id -> (lane,
        #: priority, order)``, for :meth:`queue_position`.
        self._queued: dict[str, tuple[str, int, int]] = {}
        self._queue_seq = 0
        #: Work submitted to each lane and not finished yet (jobs and short
        #: writes), so :meth:`lane_waiting` can count what waits its turn.
        self._lane_work: dict[str, set[Future[Any]]] = {}
        #: When each future of ``_lane_work`` was queued (``time.monotonic``).
        self._lane_since: dict[Future[Any], float] = {}
        self._handlers: dict[str, _Registration] = {}
        self._futures: dict[str, Future[None]] = {}
        self._contexts: dict[str, JobContext] = {}
        self._guard = threading.Lock()
        self._stopping = threading.Event()
        #: Decides whether a queued job may start now (the lab fairness
        #: cap, REQ-LAB-PAR-5); ``None`` starts everything at once.
        self._start_gate: StartGate | None = None
        #: Refuses one more heavy job of a person (:meth:`set_submit_gate`).
        self._submit_gate: SubmitGate | None = None
        self._start_lock = threading.Lock()
        #: One caller at a time starts what waits (a lifted drain and a job
        #: that was just put back both do), so no job is started twice.
        self._restart_lock = threading.RLock()
        #: Set by a stop that keeps what waits for the next start.
        self._keep_queued = False
        #: Jobs the start gate held back, waiting for their next try.
        self._deferred: dict[str, WaitReason] = {}
        self.gate_retry_seconds = 2.0
        self.finish_retry_seconds = FINISH_RETRY_SECONDS
        #: Set while the app drains for a restart: new jobs are held.
        self._holding = threading.Event()
        #: The memory guard watching this runner's jobs (:meth:`watch_memory`).
        self._memory_guard: Any = None
        #: Seconds a job may run (``None``: no limit), read on every check (:meth:`set_time_limit`, REQ-QUAL-RES-7).
        self._time_limit: Callable[[], float | None] = lambda: None
        self._time_check_seconds = 5.0
        self._time_checked = 0.0
        self._writer.on_tick = self._check_time_limit

    @property
    def store(self) -> JobStore:
        return self._store

    def watch_memory(self, guard: Any) -> None:
        """Start ``guard`` (an :class:`~stonks.app.memory_guard.MemoryGuard`
        over this runner); :meth:`shutdown` stops it."""
        self._memory_guard = guard
        guard.start()

    @property
    def lab_executor(self) -> LabExecutor:
        return self._lab_executor

    def add_finish_listener(self, listener: Callable[[str], None]) -> None:
        """Call ``listener(job_id)`` each time a job of this runner's store
        ends through :meth:`JobStore.finish`: here, or on a lab worker whose
        result lands through this store (the lab finish notice,
        REQ-LAB-PROG-11). A listener that raises is logged and skipped."""
        with self._guard:
            self._finish_listeners.append(listener)

    def _finished(self, job_id: str) -> None:
        with self._guard:
            listeners = list(self._finish_listeners)
        for listener in listeners:
            try:
                listener(job_id)
            except Exception as exc:
                _log.warning("job.finish_listener_failed", job_id=job_id, error=str(exc))

    def set_start_gate(self, gate: StartGate | None) -> None:
        """``gate(kind, owner_id)`` says whether a queued job may start now.
        A job it holds back stays ``queued`` and frees its worker; it is
        tried again every ``gate_retry_seconds``."""
        self._start_gate = gate

    def register(
        self,
        kind: str,
        handler: JobHandler,
        *,
        lock: str | None = None,
        cancellable: bool = False,
        operation: bool | None = None,
        restart: RestartPolicy | None = None,
        requeue: bool = True,
        time_limited: bool = True,
        fair_share: bool = False,
        parks: bool = True,
        on_cancel: Callable[[Job, str], None] | None = None,
    ) -> None:
        """Register ``handler`` for ``kind``. Jobs sharing a ``lock`` name
        run one at a time on that lock's own worker (e.g. every lake writer
        uses ``"lake_write"``). ``cancellable`` handlers call
        :meth:`JobContext.check_cancelled`, so a running job can be stopped.
        ``operation`` marks operator jobs (ticks, ingests, backups) whose
        cancel needs an admin; it defaults to "holds a lock lane", and
        research jobs on a lane (universe refresh) pass ``False``.
        ``restart`` says what the job does when the app restarts (see
        :data:`RestartPolicy`); every kind declares one (a test checks).
        ``requeue=False`` kinds that were queued at a stop are not started
        again after it. ``time_limited=False`` is for the few kinds that must
        never stop half way (a tick, a restore): the time limit leaves them
        alone (REQ-QUAL-RES-7). ``fair_share`` marks heavy work a person
        starts (a data fetch, an export): the per-person cap counts these
        (:meth:`set_submit_gate`, REQ-QUAL-RES-14). ``parks=False``: a
        ``wait`` kind that cannot start again from a checkpoint (a research
        session), so a drain always waits for it, and a forced stop ends it
        cancelled. ``on_cancel(job, actor)`` runs after a cancel of
        this kind was accepted (:meth:`after_cancel`)."""
        if restart is not None and restart not in RESTART_POLICIES:
            raise ValueError(f"restart must be one of {RESTART_POLICIES}, got {restart!r}")
        with self._guard:
            self._handlers[kind] = _Registration(
                handler=handler,
                lock=lock,
                cancellable=cancellable,
                operation=lock is not None if operation is None else operation,
                restart=restart,
                requeue=requeue,
                time_limited=time_limited,
                fair_share=fair_share,
                parks=parks,
                on_cancel=on_cancel,
            )
            if lock is not None and lock not in self._lanes:
                self._lanes[lock] = PriorityLane(lock)

    @property
    def kinds(self) -> list[str]:
        return sorted(self._handlers)

    @property
    def fair_share_kinds(self) -> list[str]:
        """The kinds the per-person cap of heavy work counts."""
        return sorted(k for k, reg in self._handlers.items() if reg.fair_share)

    @property
    def unlimited_kinds(self) -> list[str]:
        """The kinds the time limit never stops."""
        return sorted(k for k, reg in self._handlers.items() if not reg.time_limited)

    def set_submit_gate(self, gate: SubmitGate | None) -> None:
        """``gate(kind, owner_id)`` raises when that person may not queue one
        more ``fair_share`` job; :meth:`submit` asks it before the row
        exists."""
        self._submit_gate = gate

    def check_submit(self, kind: str, owner_id: str | None) -> None:
        """Raise when ``owner_id`` may not queue one more ``kind`` job now
        (the per-person cap). :meth:`submit` calls it, and a service calls it
        first when it charges a quota or writes a row before the submit."""
        reg = self._handlers.get(kind)
        if reg is not None and reg.fair_share and self._submit_gate is not None:
            self._submit_gate(kind, owner_id)

    def restart_policy(self, kind: str) -> RestartPolicy | None:
        reg = self._handlers.get(kind)
        return reg.restart if reg is not None else None

    def requeues(self, kind: str) -> bool:
        """Whether a queued job of ``kind`` starts again after a restart."""
        reg = self._handlers.get(kind)
        return reg is not None and reg.requeue

    # ---- the drain (docs/design/auto-deploy.md section 12) ---------------------------

    @property
    def holding(self) -> bool:
        return self._holding.is_set()

    @property
    def pausing(self) -> bool:
        """True while the app drains or stops: a queued job starts only
        after the restart, or once the drain is lifted."""
        return self._holding.is_set() or self._stopping.is_set()

    def hold(self) -> None:
        """New jobs are stored ``held`` and not started (REQ-OPS-CD-43), and
        so are the ones that wait for a worker or for the start gate: each is
        put back when its turn comes. On return no job is between the two:
        it runs, or it waits for the restart."""
        with self._start_lock:
            self._holding.set()

    def running_local(self) -> list[tuple[Job, RestartPolicy | None, bool]]:
        """``(job, restart policy, cancellable)`` for every job this process
        runs now."""
        with self._guard:
            ids = list(self._contexts)
        out: list[tuple[Job, RestartPolicy | None, bool]] = []
        for job_id in ids:
            try:
                job = self._store.get(job_id)
            except Exception:
                continue
            if job.status != "running":
                continue
            reg = self._handlers.get(job.kind)
            out.append((job, reg.restart if reg else None, bool(reg and reg.cancellable)))
        return out

    def request_park(self, *, long_jobs: Literal["wait", "checkpoint"] = "wait") -> list[str]:
        """Ask running ``checkpoint`` and ``rerun`` jobs (and, with
        ``long_jobs="checkpoint"``, cancellable ``wait`` jobs such as lab
        runs) to park at their next safe point. Returns their ids."""
        asked: list[str] = []
        with self._guard:
            contexts = dict(self._contexts)
        for job_id, ctx in contexts.items():
            reg = self._registration_for(job_id)
            if reg is None:
                continue
            park = reg.restart in ("checkpoint", "rerun") or (
                long_jobs == "checkpoint"
                and reg.restart == "wait"
                and reg.cancellable
                and reg.parks
            )
            if not park:
                continue
            # A handler's own cancel checkpoints are its safe points.
            ctx.request_park(stop=reg.cancellable and reg.restart != "checkpoint")
            asked.append(job_id)
        return asked

    def release_held(self, *, paused_only: bool = False) -> list[Job]:
        """Start every queued local job this runner does not run yet, oldest
        first: held jobs when a drain is lifted, and held, parked and queued
        jobs after a start (REQ-OPS-CD-57). A job of a kind this release no
        longer has fails with a plain sentence. ``paused_only`` (a drain
        lifted while the app runs) starts only held and parked rows, never a
        job :meth:`submit` is dispatching right now. A running job that was
        asked to park and has not yet just goes on; one already on its way
        to a checkpoint starts again as soon as it parked (:meth:`_forget`)."""
        self._holding.clear()
        with self._guard:
            running = list(self._contexts.values())
        for ctx in running:
            ctx.withdraw_park()
        return self._start_queued(paused_only=paused_only)

    def _start_queued(self, *, paused_only: bool) -> list[Job]:
        with self._restart_lock:
            return self._start_queued_locked(paused_only=paused_only)

    def _start_queued_locked(self, *, paused_only: bool) -> list[Job]:
        started: list[Job] = []
        for job in self._store.queued_local():
            if paused_only and not (job.held or job.parked):
                continue
            with self._guard:
                if job.id in self._futures or job.id in self._deferred:
                    continue
            reg = self._handlers.get(job.kind)
            if reg is None:
                self._finish_safely(
                    job.id,
                    "failed",
                    error=f"not resumed: this version has no {job.kind!r} jobs",
                )
                continue
            try:
                resume = self._store.resume_of(job.id)
            except Exception:
                resume = None
            try:
                priority = self._store.priority_of(job.id)
            except Exception:
                priority = PRIORITY_NORMAL
            ctx = JobContext(job_id=job.id, _store=self._store, resume=resume, priority=priority)
            if self._dispatch(job.id, job.kind, job.params, reg, ctx):
                started.append(job)
            else:
                self._never_started(job.id)
        return started

    def submit(
        self,
        kind: str,
        params: dict[str, Any],
        *,
        owner_id: str | None = None,
        during_drain: bool = False,
        priority: bool = False,
    ) -> Job:
        """Queue ``kind``. While the app drains for a restart the job is
        stored ``held`` and starts after it, unless ``during_drain`` (the
        backup a deploy takes before the swap). ``priority`` (trading work:
        the scheduled price ingest) starts before older waiting work on the
        same lock lane (REQ-OPS-SCHED-20)."""
        if self._stopping.is_set():
            raise ConflictError("job runner is shutting down")
        reg = self._handlers.get(kind)
        if reg is None:
            raise ValidationError(f"unknown job kind {kind!r}; known: {self.kinds}")
        self.check_submit(kind, owner_id)
        if self._lab_executor.offloads(kind, params):
            return self._offload(kind, params, owner_id)
        rank = PRIORITY_TRADING if priority else PRIORITY_NORMAL
        if self._holding.is_set() and not during_drain:
            job = self._store.create(kind, params, owner_id=owner_id, held=True, priority=rank)
            _log.info("job.held", job_id=job.id, kind=kind)
            return job
        job = self._store.create(kind, params, owner_id=owner_id, priority=rank)
        ctx = JobContext(
            job_id=job.id, _store=self._store, during_drain=during_drain, priority=rank
        )
        if not self._dispatch(job.id, kind, job.params, reg, ctx):
            self._finish_safely(job.id, "cancelled", error="server shut down before start")
            raise ConflictError("job runner is shutting down")
        return job

    def _dispatch(
        self,
        job_id: str,
        kind: str,
        params: dict[str, Any],
        reg: _Registration,
        ctx: JobContext,
    ) -> bool:
        """Hand a queued job to its lane at the rank it was submitted with:
        the one way to a worker, for a new job, one a restart held and one
        the start gate put back. False when the runner is stopping; what
        becomes of the row is the caller's choice."""
        rank = ctx.priority
        try:
            with self._guard:
                if self._stopping.is_set():
                    raise RuntimeError("stopping")
                self._queue_seq += 1
                # one the gate put back keeps the place it showed
                self._queued.setdefault(job_id, (reg.lock or "general", rank, self._queue_seq))
                if reg.lock is None:
                    future = self._executor.submit(self._run, job_id, kind, params, ctx)
                else:
                    future = self._lanes[reg.lock].submit_at(
                        rank, self._run, job_id, kind, params, ctx
                    )
                self._deferred.pop(job_id, None)
                self._futures[job_id] = future
                self._contexts[job_id] = ctx
        except RuntimeError:  # stopping, or an executor already shut down
            with self._guard:
                self._deferred.pop(job_id, None)
                self._queued.pop(job_id, None)
                self._contexts.pop(job_id, None)
            return False
        # Outside the guard: a future that already finished runs the
        # callback right here, and _forget takes the guard.
        future.add_done_callback(lambda f, jid=job_id: self._forget(jid, f))
        if reg.lock is not None:
            self._track_lane(reg.lock, future)
        _log.info("job.submitted", job_id=job_id, kind=kind, lane=reg.lock or "general")
        return True

    def _never_started(self, job_id: str) -> None:
        """A stop came before a waiting job started: it waits for the next
        start, or ends cancelled when the stop keeps nothing."""
        if not self._keep_queued:
            self._finish_safely(job_id, "cancelled", error="server shut down before start")
            return
        try:
            self._store.hold_queued([job_id])
        except Exception as exc:  # it stays queued either way
            _log.warning("job.hold_failed", error=str(exc))

    def _offload(self, kind: str, params: dict[str, Any], owner_id: str | None) -> Job:
        """Queue ``kind`` for the lab executor; this process never runs it."""
        executor = self._lab_executor
        executor.prepare(kind, params)
        job = self._store.create(kind, params, owner_id=owner_id, executor=executor.name)
        _log.info("job.submitted", job_id=job.id, kind=kind, lane=f"executor:{executor.name}")
        return job

    def run_claimed(self, job_id: str, ctx: JobContext | None = None) -> JobStatus:
        """Run a job another component already moved to ``running`` (a lab
        worker's claim), here and now, and return its final status. Errors,
        cancellation and result storage work exactly as for submitted jobs."""
        job = self._store.get(job_id)
        ctx = ctx or JobContext(job_id=job_id, _store=self._store)
        log = _log.bind(job_id=job_id, kind=job.kind)
        if job.kind not in self._handlers:
            self._finish_safely(job_id, "failed", error=f"unknown job kind {job.kind!r}")
        else:
            try:
                self._execute(job_id, job.kind, job.params, ctx, log, claimed=True)
            except BaseException as exc:  # same last resort as _run
                message = format_exception(exc, self.secrets())
                log.error("job.runner_error", error=message, error_type=type(exc).__name__)
                self._finish_crashed(job_id, message)
        final = self._store.get(job_id)
        return final.status if final.is_terminal else "failed"

    def run_in_lane[T](self, lane: str, fn: Callable[[], T], *, timeout: float | None = None) -> T:
        """Run a short write ``fn`` on ``lane``'s worker and wait for it, so
        it never overlaps the lane's jobs (e.g. a universe delete beside a
        refresh on ``lake_write``). :class:`BusyError` (HTTP 503 with
        ``Retry-After``) when the lane stays busy for ``timeout`` seconds
        (default ``LANE_WAIT_SECONDS``); the write is then dropped, never
        run later, and the wait is logged with the lane and the write. Errors raised by ``fn`` propagate. While it waits it counts
        in :meth:`lane_waiting`, so a long holder that asks (the in-app
        backfill) lets it in between chunks."""
        if self._stopping.is_set():
            raise ConflictError("job runner is shutting down")
        future = self._lane_executor(lane).submit(fn)
        self._track_lane(lane, future)
        wait = LANE_WAIT_SECONDS if timeout is None else timeout
        try:
            return future.result(timeout=wait)
        except FutureTimeout:
            if future.cancel():
                _log.warning(
                    "jobs.lane_wait_timeout",
                    lane=lane,
                    write=getattr(fn, "__qualname__", type(fn).__name__),
                    seconds=wait,
                )
                raise BusyError(
                    f"the {lane} lane is busy with a running job; retry in a moment"
                ) from None
            return future.result()  # it started just now: let it finish

    @contextmanager
    def without_worker(
        self, ctx: JobContext, *, on_wait: Callable[[], None] | None = None
    ) -> Iterator[None]:
        """Lend this job's general worker to other jobs for the block, in
        which it only waits for another job, and take one back after it.
        ``on_wait`` is called when none is free then. The job stays
        ``running`` and a cancel stops both waits. Nothing changes for a job
        that holds no general worker (a lane's job, or a lab worker's)."""
        if not self._executor.give_back():
            yield
            return
        yield  # a job that ends in there needs no worker any more
        if self._executor.take(0):
            return
        if on_wait is not None:
            on_wait()
        while not self._executor.take(1.0):
            ctx.check_cancelled()

    @contextmanager
    def hold_lane(self, lane: str, *, timeout: float) -> Iterator[None]:
        """Keep ``lane`` to the block: nothing else on it runs until the
        block ends (a tick holds ``lake_write`` so its reads see one lake,
        REQ-PORT-TICK-22). The work running now ends first, then this goes
        ahead of waiting research writes (REQ-OPS-SCHED-20), and a long
        holder that asks (the in-app backfill) lets it in between chunks.
        ``ConflictError`` when the lane stays busy for ``timeout`` seconds;
        the hold is then dropped, never taken later."""
        if self._stopping.is_set():
            raise ConflictError("job runner is shutting down")
        acquired = threading.Event()
        release = threading.Event()

        def hold() -> None:
            acquired.set()
            release.wait()

        future = self._lane_executor(lane).submit_at(PRIORITY_TRADING, hold)
        self._track_lane(lane, future)
        ends = time.monotonic() + timeout
        while not acquired.wait(min(0.5, max(0.0, ends - time.monotonic()))):
            if self._stopping.is_set() and future.cancel():
                raise ConflictError("job runner is shutting down")
            if time.monotonic() < ends:
                continue
            if future.cancel():
                raise ConflictError(
                    f"the {lane} lane stayed busy for {timeout:.0f} s with a running job;"
                    " try again when it ends"
                )
            acquired.wait()  # it started just now: keep it
            break
        try:
            yield
        finally:
            release.set()

    def _lane_executor(self, lane: str) -> PriorityLane:
        with self._guard:
            executor = self._lanes.get(lane)
            if executor is None:
                executor = self._lanes[lane] = PriorityLane(lane)
            return executor

    def queue_position(self, job_id: str) -> int | None:
        """``job_id``'s place in its lane's queue (1 starts next), trading
        work first, then in dispatch order; ``None`` when it is not waiting
        here (REQ-API-JOBS-7)."""
        with self._guard:
            mine = self._queued.get(job_id)
            if mine is None:
                return None
            lane, rank, seq = mine
            ahead = sum(
                1 for other in self._queued.values() if other[0] == lane and other[1:] < (rank, seq)
            )
        return ahead + 1

    def wait_reason(self, job_id: str) -> WaitReason | None:
        """Why ``job_id`` waits here: ``own_limit`` while the start gate
        holds it back, ``memory`` while short memory does, ``queue`` while it waits in its lane, else ``None``
        (REQ-LAB-PAR-7)."""
        with self._guard:
            held = self._deferred.get(job_id)
            return held or ("queue" if job_id in self._queued else None)

    def lane_waiting(self, lane: str) -> int:
        """Work queued on ``lane`` that has not started yet: lane jobs and
        short writes waiting their turn (the work holding the lane now is
        not counted)."""
        with self._guard:
            work = list(self._lane_work.get(lane, ()))
        return sum(1 for f in work if not f.running() and not f.done())

    def lane_waits(self) -> dict[str, tuple[int, float]]:
        """Per lane: the work waiting its turn and how many seconds the
        oldest of it has waited, for the metrics (REQ-QUAL-OBS-4)."""
        now = time.monotonic()
        with self._guard:
            work = {
                lane: [(f, self._lane_since.get(f, now)) for f in self._lane_work.get(lane, ())]
                for lane in self._lanes
            }
        out = {}
        for lane, rows in work.items():
            waits = [now - since for f, since in rows if not f.running() and not f.done()]
            out[lane] = (len(waits), max(waits, default=0.0))
        return out

    def _track_lane(self, lane: str, future: Future[Any]) -> None:
        with self._guard:
            self._lane_work.setdefault(lane, set()).add(future)
            self._lane_since[future] = time.monotonic()
        # a future already done runs the callback here, after the add
        future.add_done_callback(lambda f, name=lane: self._untrack_lane(name, f))

    def _untrack_lane(self, lane: str, future: Future[Any]) -> None:
        with self._guard:
            self._lane_work.get(lane, set()).discard(future)
            self._lane_since.pop(future, None)

    def _cancellable_kind(self, kind: str) -> bool:
        reg = self._handlers.get(kind)
        return reg is not None and reg.cancellable

    def lane(self, kind: str) -> str | None:
        """The lock lane ``kind`` runs on, or ``None`` for the general pool."""
        reg = self._handlers.get(kind)
        return reg.lock if reg is not None else None

    def is_operation(self, kind: str) -> bool:
        """True for operator jobs (ticks, ingests, backups), whose cancel
        needs an admin (see :meth:`register`)."""
        reg = self._handlers.get(kind)
        return reg is not None and reg.operation

    def cancel(self, job_id: str) -> Job:
        """Cancel a queued job, or request cancellation of a running job whose
        kind is ``cancellable`` (it stops at its next checkpoint and ends
        ``cancelled``). Anything else is a :class:`ConflictError`."""
        job = self._store.get(job_id)
        if job.status == "queued":
            try:
                cancelled = self._store.cancel(job_id)
                with self._guard:
                    self._queued.pop(job_id, None)
                return cancelled
            except ConflictError:
                job = self._store.get(job_id)  # claimed in the meantime
        if job.status == "running":
            reg = self._handlers.get(job.kind)
            with self._guard:
                ctx = self._contexts.get(job_id)
            if reg is not None and reg.cancellable and ctx is not None:
                ctx.request_cancel()
                try:
                    self._store.request_cancel(job_id)
                except Exception as exc:  # the flag in memory still stops it
                    _log.warning("job.cancel_flag_failed", job_id=job_id, error=str(exc))
                _log.info("job.cancel_requested", job_id=job_id, kind=job.kind)
                return self._store.get(job_id)
            if reg is not None and reg.cancellable and self._lab_executor.request_cancel(job_id):
                if self._store.get(job_id).status == "running":  # else its worker was gone
                    self._store.set_progress(job_id, job.progress, CANCEL_REQUESTED_MESSAGE)
                _log.info("job.cancel_requested", job_id=job_id, kind=job.kind, lane="worker")
                return self._store.get(job_id)
            raise ConflictError(f"job {job_id} is running and cannot be cancelled")
        if job.status == "cancelled":
            return job  # a second cancel is a no-op (REQ-API-JOBS-12)
        raise JobAlreadyFinished(job_id, job.status)

    def after_cancel(self, job: Job, actor: str) -> None:
        """Run the kind's ``on_cancel`` hook for an accepted cancel. A
        failing hook is logged and never undoes the cancel."""
        reg = self._handlers.get(job.kind)
        if reg is None or reg.on_cancel is None:
            return
        try:
            reg.on_cancel(job, actor)
        except Exception as exc:
            _log.error("job.cancel_hook_failed", job_id=job.id, kind=job.kind, error=str(exc))

    def is_tracked(self, job_id: str) -> bool:
        """True while this runner still holds the job (queued or running).
        A non-terminal job that is not tracked will never be updated by this
        process (e.g. its final status write kept failing)."""
        with self._guard:
            if job_id in self._futures or job_id in self._deferred:
                return True
        try:
            return self._lab_executor.tracks(job_id)
        except Exception:
            return False

    def wait(self, job_id: str, timeout: float | None = None, *, until_paused: bool = False) -> Job:
        """Block until the job is terminal (or ``timeout`` elapses). Returns
        early, non-terminal, when this runner no longer tracks the job.
        ``until_paused``: also return a queued job that a drain or a stop
        holds back (:attr:`pausing`), for a caller the drain waits for: it
        would wait for a job that waits for it."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with self._guard:
                future = self._futures.get(job_id)
                deferred = job_id in self._deferred
            if future is None and not deferred:
                break
            left = None if deadline is None else deadline - time.monotonic()
            if left is not None and left <= 0:
                return self._store.get(job_id)
            if future is None:  # held back by the start gate: wait for its next try
                time.sleep(0.02)
                continue
            try:
                future.result(timeout=left)
            except FutureTimeout:
                return self._store.get(job_id)
            except Exception:  # _run never raises; cancelled futures do
                pass
            with self._guard:
                again = job_id in self._deferred or self._futures.get(job_id) not in (
                    None,
                    future,
                )
            if not again:
                # The handler is done: whatever the row says now is final for
                # this process (a failed status write stays non-terminal).
                return self._store.get(job_id)
        job = self._store.get(job_id)
        while not job.is_terminal:
            if until_paused and job.status == "queued" and self.pausing:
                break
            if deadline is None:
                # Only an offloaded job can still finish: a worker runs it.
                if not self._lab_executor.tracks(job_id):
                    # The worker may have finished it since the last read.
                    job = self._store.get(job_id)
                    break
                time.sleep(0.05)
            elif time.monotonic() < deadline:
                time.sleep(0.02)
            else:
                break
            job = self._store.get(job_id)
        return job

    def shutdown(self, wait: bool = True, *, keep_queued: bool = False) -> None:
        """Stop accepting work.

        - Jobs that never started are cancelled.
        - Running ``cancellable`` jobs (lab runs, backtests, sweeps) are asked
          to stop and end ``cancelled`` at their next checkpoint.
        - Other running jobs (ticks, and ingests, which are cancellable
          but ``checkpoint`` jobs) run to completion.

        ``wait=False`` returns without joining workers, but it cannot make
        the process exit sooner: ``concurrent.futures`` joins every worker
        thread at interpreter exit, so the process lives until the running
        jobs return. A job still running when the process is killed is
        marked ``interrupted`` by :meth:`JobStore.recover_interrupted` at the
        next startup.

        ``keep_queued`` (the app's own stop): jobs that never started stay
        ``queued`` (held) and start after the next start, and running
        cancellable or checkpoint jobs park instead of ending cancelled
        (docs/design/auto-deploy.md section 12).
        """
        self._keep_queued = keep_queued
        self._stopping.set()
        if self._memory_guard is not None:
            self._memory_guard.stop()
        with self._guard:
            pending = dict(self._futures)
            contexts = dict(self._contexts)
        kept: list[str] = []
        for job_id, future in pending.items():
            if future.cancel():
                if keep_queued:
                    kept.append(job_id)
                else:
                    self._finish_safely(job_id, "cancelled", error="server shut down before start")
            elif job_id in contexts:
                reg = self._registration_for(job_id)
                if reg is None:
                    continue
                if keep_queued and reg.restart in ("checkpoint", "rerun"):
                    contexts[job_id].request_park()
                # A checkpoint job (an ingest) parks at its next batch or
                # runs to its end: a stop never cancels it half way.
                if reg.cancellable and reg.restart != "checkpoint":
                    if keep_queued and reg.parks:
                        contexts[job_id].request_park()
                    contexts[job_id].request_cancel()
        if kept:
            try:
                self._store.hold_queued(kept)
            except Exception as exc:  # they stay queued either way
                _log.warning("job.hold_failed", error=str(exc))
        executors = [self._executor, *self._lanes.values()]
        for executor in executors:
            executor.shutdown(wait=False, cancel_futures=True)
        if wait:
            for executor in executors:
                executor.shutdown(wait=True)
            self._writer.stop()
        else:
            self._writer.drain()

    # ---- internals ---------------------------------------------------------

    def _registration_for(self, job_id: str) -> _Registration | None:
        try:
            return self._handlers.get(self._store.get(job_id).kind)
        except Exception:
            return None

    def _forget(self, job_id: str, future: Future[None] | None = None) -> None:
        with self._guard:
            if future is not None and self._futures.get(job_id) is not future:
                return  # the start gate already handed the job a new future
            self._futures.pop(job_id, None)
            ctx = self._contexts.get(job_id)
            if job_id not in self._deferred:
                self._contexts.pop(job_id, None)
                self._queued.pop(job_id, None)
        if ctx is not None and (ctx.parked or ctx.held) and not self.pausing:
            # It parked or was put back after the drain was lifted: go on now.
            self._start_queued(paused_only=True)

    def _gate_holds(self, job_id: str, kind: str) -> WaitReason | None:
        """What keeps ``job_id`` waiting now: the start gate or short memory,
        else ``None``."""
        gate = self._start_gate
        memory = self._memory_holds(kind)
        if gate is None and not memory:
            return None
        try:
            job = self._store.get(job_id)
            if job.status != "queued":  # cancelled while it waited: the claim skips it
                return None
            if gate is not None and not gate(kind, job.owner_id):
                return "own_limit"
            return "memory" if memory else None
        except Exception as exc:  # a broken gate never blocks work
            _log.warning("job.start_gate_failed", job_id=job_id, error=str(exc))
            return None

    def _memory_holds(self, kind: str) -> bool:
        """Whether a research ``kind`` (cancellable, not an operator job)
        waits because the memory guard reads memory short: starting it then
        would only get it stopped (REQ-LEAD-RANK-20). Operator jobs never
        wait here, and a failed reading never blocks work."""
        guard = self._memory_guard
        reg = self._handlers.get(kind)
        if guard is None or reg is None or not reg.cancellable or reg.operation:
            return False
        try:
            return bool(guard.holds_starts())
        except Exception as exc:  # a broken reading never blocks work
            _log.warning("job.memory_hold_failed", kind=kind, error=str(exc))
            return False

    def _put_back(
        self, job_id: str, kind: str, params: dict[str, Any], ctx: JobContext, log: Any
    ) -> None:
        """The turn of a job came while the app drains: it is held, as one
        asked for now would be, and starts once the drain ends."""
        try:
            self._retrying("hold", job_id, lambda: self._store.hold_queued([job_id]))
        except Exception as exc:  # not stored: look again soon, never lose it
            log.warning("job.hold_failed", error=str(exc))
            self._defer(job_id, kind, params, ctx, "restart")
            return
        ctx.held = True
        log.info("job.held", reason="drain")

    def _defer(
        self, job_id: str, kind: str, params: dict[str, Any], ctx: JobContext, why: WaitReason
    ) -> None:
        """Try ``job_id`` again after ``gate_retry_seconds``; it stays
        queued and its worker is free meanwhile. ``why`` is what it waits for."""
        with self._guard:
            self._deferred[job_id] = why
            self._contexts[job_id] = ctx

        def retry() -> None:
            if not self._dispatch(job_id, kind, params, self._handlers[kind], ctx):
                self._never_started(job_id)

        timer = threading.Timer(self.gate_retry_seconds, retry)
        timer.daemon = True
        timer.start()

    def _retrying[T](self, op: str, job_id: str, fn: Callable[[], T]) -> T:
        """Run a job-row write, retrying SQLite errors with back-off."""
        for attempt, delay in enumerate((*self._retry_delays, None)):
            try:
                return fn()
            except sqlite3.Error as exc:
                if delay is None:
                    raise
                _log.warning(
                    "job.store_retry", job_id=job_id, op=op, attempt=attempt + 1, error=str(exc)
                )
                time.sleep(delay)
        raise AssertionError("unreachable")  # pragma: no cover

    def _finish_safely(
        self,
        job_id: str,
        status: Literal["succeeded", "failed", "cancelled"],
        *,
        result: Any = None,
        error: str | None = None,
        error_detail: str | None = None,
        progress_json: str | None = None,
    ) -> bool:
        """Last-resort terminal write: retried, and never raises. When it
        still fails (a full disk, a lock held for long) it is tried again
        every :data:`FINISH_RETRY_SECONDS` until it lands, so the row does
        not stay ``running`` (REQ-OPS-XC-13). A stop before that leaves it to
        the next startup's :meth:`JobStore.recover_interrupted`. Streams end
        on their own because the runner stops tracking the job."""
        try:
            self._retrying(
                "finish",
                job_id,
                lambda: self._store.finish(
                    job_id,
                    status,
                    result=result,
                    error=error,
                    error_detail=error_detail,
                    progress_json=progress_json,
                ),
            )
            return True
        except Exception as exc:
            _log.error(
                "job.finish_failed",
                job_id=job_id,
                status=status,
                error=redact_secrets(str(exc), self.secrets()),
                error_type=type(exc).__name__,
            )
            if isinstance(exc, sqlite3.Error):
                self._finish_later(
                    job_id,
                    lambda: self._store.finish(
                        job_id,
                        status,
                        result=result,
                        error=error,
                        error_detail=error_detail,
                        progress_json=progress_json,
                    ),
                )
            return False

    def _finish_later(self, job_id: str, write: Callable[[], object]) -> None:
        """Try a terminal write again in the background until it lands."""

        def again() -> None:
            if self._stopping.is_set():
                return  # the next start closes the row
            try:
                write()
            except sqlite3.Error as exc:
                _log.warning("job.finish_still_failing", job_id=job_id, error=str(exc))
                self._finish_later(job_id, write)
            except Exception as exc:  # nothing a retry can fix
                _log.error("job.finish_gave_up", job_id=job_id, error=str(exc))
            else:
                _log.info("job.finished_late", job_id=job_id)

        timer = threading.Timer(self.finish_retry_seconds, again)
        timer.daemon = True
        timer.start()

    def _finish_crashed(self, job_id: str, message: str, progress_json: str | None = None) -> bool:
        """Fail a job that raised an unexpected exception: a plain sentence
        for everyone, the (redacted) exception text for admins."""
        return self._finish_safely(
            job_id,
            "failed",
            error=JOB_CRASH_MESSAGE,
            error_detail=message,
            progress_json=progress_json,
        )

    def _frozen(
        self, ctx: JobContext, status: Literal["succeeded", "failed", "cancelled"]
    ) -> str | None:
        """Stop writing ``ctx``'s progress and return its tree closed as
        ``status`` (``None`` when the job never started reporting)."""
        # Until the end is stored, a reader gets the stored row and no longer
        # the live tree, so store that tree once more: the bar never goes back.
        self._writer.flush(ctx.job_id)
        self._writer.remove(ctx.job_id)
        try:
            if not ctx.tracker.started:
                return None
            ctx.tracker.freeze(status)
            return _dumps_progress(ctx.tracker.snapshot())
        except Exception as exc:  # never lose the outcome over progress
            _log.warning("job.progress_freeze_failed", job_id=ctx.job_id, error=str(exc))
            return None

    def _park(self, job_id: str, ctx: JobContext, resume: Any, log: Any) -> None:
        """Back to ``queued`` with its cursor: it resumes after the start."""
        self._writer.remove(job_id)
        try:
            self._retrying("park", job_id, lambda: self._store.park(job_id, resume))
        except Exception as exc:  # the row stays running; the next start fails it
            log.error("job.park_failed", error=redact_secrets(str(exc), self.secrets()))
            return
        ctx.parked = True
        log.info("job.parked", cursor=resume is not None)

    def _fail(self, job_id: str, ctx: JobContext, log: Any, exc: Exception) -> None:
        """End a job whose handler raised: ``failed`` with the plain reason
        of an :class:`AppError`, a crash (with its traceback logged) for
        anything else."""
        if isinstance(exc, AppError):
            message = redact_secrets(str(exc), self.secrets())
            log.warning("job.failed", error=message, error_type=type(exc).__name__)
            detail = exc.admin_detail
            self._finish_safely(
                job_id,
                "failed",
                result=exc.result if isinstance(exc, JobFailedWithResult) else None,
                error=message,
                error_detail=None if detail is None else redact_secrets(detail, self.secrets()),
                progress_json=self._frozen(ctx, "failed"),
            )
            return
        message = format_exception(exc, self.secrets())
        trace = redact_secrets("".join(traceback.format_exception(exc)), self.secrets())
        log.error("job.crashed", error=message, error_type=type(exc).__name__, traceback=trace)
        # a full disk, a held lock or a lost database has its own sentence
        # (REQ-QUAL-RES-10), and so has a pool the system ended for memory.
        # Anything else is a crash on our side
        self._finish_safely(
            job_id,
            "failed",
            error=storage_failure(exc)
            or (WORKERS_LOST_MESSAGE if isinstance(exc, WorkersLost) else JOB_CRASH_MESSAGE),
            error_detail=message,
            progress_json=self._frozen(ctx, "failed"),
        )

    def _abort(self, job_id: str, ctx: JobContext, log: Any) -> None:
        """End a job the app stopped (the memory guard): ``failed`` with
        the plain reason."""
        log.warning("job.aborted", reason=ctx.abort_reason)
        self._finish_safely(
            job_id,
            "failed",
            result=self._partial(ctx, log),
            error=ctx.abort_reason,
            progress_json=self._frozen(ctx, "failed"),
        )

    @staticmethod
    def _partial(ctx: JobContext, log: Any) -> Any:
        """What a stopped job found so far (:attr:`JobContext.partial`), as
        plain data. It never keeps the job from ending."""
        if ctx.partial is None:
            return None
        try:
            return to_jsonable(ctx.partial())
        except Exception as exc:
            log.warning("job.partial_failed", error=str(exc), error_type=type(exc).__name__)
            return None

    def set_time_limit(
        self, limit: Callable[[], float | None], *, check_seconds: float = 5.0
    ) -> None:
        """``limit()`` is the seconds a job may run (``None`` or 0 and below:
        no limit). Checked every ``check_seconds`` while jobs run;
        an overdue one is stopped like the memory guard stops it
        (:meth:`stop_overdue`)."""
        self._time_limit = limit
        self._time_check_seconds = check_seconds

    def _check_time_limit(self) -> None:
        now = time.monotonic()
        if now - self._time_checked < self._time_check_seconds:
            return
        self._time_checked = now
        limit = self._time_limit()
        if limit is not None and limit > 0:
            self.stop_overdue(limit)

    def stop_overdue(self, limit_seconds: float) -> list[str]:
        """Stop every running job that started more than ``limit_seconds``
        ago: at its next safe point (between two bars, tickers or tables) it
        ends ``failed`` with a plain sentence that names the time limit.
        Kinds registered ``time_limited=False`` (ticks, restores) run to
        their end. Returns the ids."""
        cutoff = datetime.now(UTC).timestamp() - limit_seconds
        hours = limit_seconds / 3600.0
        reason = (
            f"The job passed its time limit of {hours:g} hours and was stopped. "
            "Try a smaller run, or ask an admin to raise [jobs] timeout_minutes."
        )
        asked = self._abort_running(
            reason,
            lambda reg: reg.time_limited,
            started_before=datetime.fromtimestamp(cutoff, tz=UTC),
        )
        if asked:
            _log.warning("jobs.time_limit", job_ids=asked, limit_seconds=limit_seconds)
        return asked

    def abort_research(
        self,
        reason: str,
        *,
        started_after: datetime | None = None,
    ) -> list[str]:
        """Stop every running research job of this process that can stop
        (cancellable, not an operator job): each ends ``failed`` with
        ``reason`` at its next checkpoint, and a lake query it is in is
        interrupted. Ticks, ingests and backups are never touched. With
        ``started_after``, only jobs that started later are stopped (the
        memory guard's trip, app/memory_guard.py). Returns the ids asked to
        stop (jobs already asked are left out)."""
        return self._abort_running(
            reason,
            lambda reg: reg.cancellable and not reg.operation,
            started_after=started_after,
        )

    def _abort_running(
        self,
        reason: str,
        wanted: Callable[[_Registration], bool],
        *,
        started_after: datetime | None = None,
        started_before: datetime | None = None,
    ) -> list[str]:
        """Ask every running job whose registration is ``wanted`` (and that
        started inside the window) to stop with ``reason``."""
        with self._guard:
            contexts = dict(self._contexts)
        asked: list[str] = []
        for job_id, ctx in contexts.items():
            if ctx.abort_reason is not None:
                continue
            reg = self._registration_for(job_id)
            if reg is None or not wanted(reg):
                continue
            try:
                job = self._store.get(job_id)
            except Exception:
                if started_before is not None:
                    continue  # its age is unknown: the next check decides
                job = None  # the guard stops an unreadable row anyway
            if job is not None:
                if job.status != "running":
                    continue
                if (
                    started_after is not None
                    and job.started_at is not None
                    and job.started_at <= started_after
                ):
                    continue
                if started_before is not None and (
                    job.started_at is None or job.started_at > started_before
                ):
                    continue
            ctx.request_abort(reason)
            asked.append(job_id)
        return asked

    def _run(self, job_id: str, kind: str, params: dict[str, Any], ctx: JobContext) -> None:
        log = _log.bind(job_id=job_id, kind=kind)
        try:
            self._execute(job_id, kind, params, ctx, log)
        except BaseException as exc:  # last resort: never leave a job silently stuck
            message = format_exception(exc, self.secrets())
            log.error("job.runner_error", error=message, error_type=type(exc).__name__)
            self._finish_crashed(job_id, message)

    def _execute(
        self,
        job_id: str,
        kind: str,
        params: dict[str, Any],
        ctx: JobContext,
        log: Any,
        *,
        claimed: bool = False,
    ) -> None:
        reg = self._handlers[kind]
        # A job still queued in its lane at shutdown must not start.
        if self._stopping.is_set():
            if not claimed:
                with contextlib.suppress(Exception):
                    self._store.hold_queued([job_id])
                return
            self._finish_safely(job_id, "cancelled", error="server shut down before start")
            return
        if not claimed:
            # the drain, the gate and the claim together: no race past either
            with self._start_lock:
                if self._holding.is_set() and not ctx.during_drain:
                    self._put_back(job_id, kind, params, ctx, log)
                    return
                if why := self._gate_holds(job_id, kind):
                    log.debug("job.held", reason=why)
                    self._defer(job_id, kind, params, ctx, why)
                    return
                if not self._retrying("claim", job_id, lambda: self._store.claim(job_id)):
                    log.info("job.skipped", reason="not queued (cancelled)")
                    return
                with self._guard:
                    self._queued.pop(job_id, None)
        log.info("job.started")
        ctx.tracker.start(_kind_label(kind))
        self._writer.add(ctx)
        self._writer.start()
        try:
            # core.cancel.checkpoint() anywhere below (the backtest bar loop)
            # stops the job once it is cancelled or aborted
            with tracking(ctx.tracker), cancellation(ctx.check_cancelled):
                result = reg.handler(params, ctx)
        except JobParked as parked:
            self._park(job_id, ctx, ctx.cursor if parked.resume is None else parked.resume, log)
            return
        except JobCancelled:
            if ctx.abort_reason is not None:
                self._abort(job_id, ctx, log)
                return
            if ctx.park_requested:
                # Its cancel checkpoint was the safe point: run it again,
                # from the cursor the handler kept (if any).
                self._park(job_id, ctx, ctx.cursor, log)
                return
            log.info("job.cancelled_while_running")
            self._finish_safely(
                job_id,
                "cancelled",
                result=self._partial(ctx, log),
                error="cancelled while running",
                progress_json=self._frozen(ctx, "cancelled"),
            )
            return
        except Exception as exc:
            if not ctx.cancel_requested:
                self._fail(job_id, ctx, log, exc)
                return
            if ctx.abort_reason is not None:
                self._abort(job_id, ctx, log)
                return
            if ctx.park_requested:
                # A drain's park interrupted a lake query (backtests and
                # sweeps now take that path too): run it again after the
                # start, never end it cancelled.
                log.info("job.parked_while_running", interrupted=type(exc).__name__)
                self._park(job_id, ctx, ctx.cursor, log)
                return
            # the cancel interrupted a running call (a lake query, P49)
            log.info("job.cancelled_while_running", interrupted=type(exc).__name__)
            self._finish_safely(
                job_id,
                "cancelled",
                result=self._partial(ctx, log),
                error="cancelled while running",
                progress_json=self._frozen(ctx, "cancelled"),
            )
            return
        except BaseException:
            self._writer.remove(job_id)
            raise
        frozen = self._frozen(ctx, "succeeded")
        try:
            self._retrying(
                "finish",
                job_id,
                lambda: self._store.finish(
                    job_id, "succeeded", result=result, progress_json=frozen
                ),
            )
        except sqlite3.Error as exc:
            log.error("job.finish_failed", status="succeeded", error=str(exc))
            self._finish_later(
                job_id,
                lambda: self._store.finish(
                    job_id, "succeeded", result=result, progress_json=frozen
                ),
            )
            return
        except Exception as exc:  # e.g. unserializable result
            log.error("job.result_unstorable", error=str(exc))
            self._finish_safely(
                job_id, "failed", error=f"could not store result: {type(exc).__name__}"
            )
            return
        log.info("job.succeeded")


def _row_to_job(
    row: Any,
    *,
    tree: bool = False,
    cancellable_kind: Callable[[str], bool] | None = None,
    stall_after: float | None = None,
) -> Job:
    keys = row.keys()
    status = row["status"]
    if status == "failed" and "interrupted_at" in keys and row["interrupted_at"] is not None:
        status = "interrupted"
    kind = row["kind"]
    doc = parse_document(row["progress_json"]) if "progress_json" in keys else None
    if doc is not None and status in TERMINAL_STATUSES and _has_live_nodes(doc):
        # The process ended without closing the tree (it died, or a remote
        # worker's last heartbeat came before the end): close it the way
        # the job ended.
        doc = freeze_snapshot(doc, "failed" if status == "interrupted" else status)
    progress_tree: JobProgress | None = None
    steps: list[ProgressStep] = []
    if doc is not None:
        try:
            if tree:
                progress_tree = JobProgress.model_validate(doc)
                steps = list(progress_tree.active_path)
            else:
                steps = [ProgressStep.model_validate(s) for s in doc.get("active_path") or []]
        except Exception:  # a document this server cannot read: the bar only
            doc, progress_tree, steps = None, None, []
    if status == "queued":
        cancellable = True
    elif status == "running":
        cancellable = cancellable_kind is not None and cancellable_kind(kind)
    else:
        cancellable = False
    cancel_at = row["cancel_requested_at"] if "cancel_requested_at" in keys else None
    stored = row["result_json"] if "result_json" in keys else None  # a list leaves it out
    now = datetime.now(UTC)
    updated_at = None if doc is None else _parse_ts(doc.get("updated_at"))
    eta_seconds = None if doc is None else doc.get("eta_seconds")
    stalled_since: datetime | None = None
    stalled_step: str | None = None
    if status == "running" and cancellable and stall_after is not None:
        moved = updated_at or _progress_moved_at(row)
        if moved is not None and moved.tzinfo is None:
            moved = moved.replace(tzinfo=UTC)
        if moved is not None and (now - moved).total_seconds() >= stall_after:
            stalled_since = moved
            stalled_step = progress_sentence(doc) or row["progress_message"]
            eta_seconds = None  # counted from units that stopped moving
    return Job(
        id=row["id"],
        kind=kind,
        params=json.loads(row["params_json"]),
        status=status,
        progress=float(row["progress"]),
        message=row["progress_message"],
        result=None if stored is None else json.loads(stored),
        has_result=bool(row["has_result"]) if "has_result" in keys else stored is not None,
        error=row["error"],
        error_detail=row["error_detail"],
        created_at=datetime.fromisoformat(row["created_at"]),
        started_at=_parse_ts(row["started_at"]),
        finished_at=_parse_ts(row["finished_at"]),
        owner_id=row["owner_id"],
        progress_tree=progress_tree,
        steps=steps,
        eta_seconds=eta_seconds,
        updated_at=updated_at,
        alive_at=None if doc is None else _parse_ts(doc.get("alive_at")),
        cancellable=cancellable,
        cancel_requested=status == "running" and cancel_at is not None,
        stalled_since=stalled_since,
        stalled_step=stalled_step,
        server_time=now,
        held=status == "queued" and "held_at" in keys and row["held_at"] is not None,
        parked=status == "queued" and "parked_at" in keys and row["parked_at"] is not None,
    )


def _progress_moved_at(row: Any) -> datetime | None:
    """When a job with no progress tree last changed its progress, else
    when it started."""
    keys = row.keys()
    for column in ("progress_at", "started_at"):
        if column in keys and row[column]:
            return _parse_ts(row[column])
    return None


def _has_live_nodes(doc: dict[str, Any]) -> bool:
    """True while a stored tree still says something runs."""
    if doc.get("active_path") or doc.get("eta_seconds") is not None:
        return True
    root = doc.get("root") or {}
    if root.get("status") in ("running", "pending"):
        return True
    stack = list(root.get("children") or [])
    while stack:
        node = stack.pop()
        if node.get("status") == "running":
            return True
        stack.extend(node.get("children") or [])
    return False


def _dumps_progress(doc: dict[str, Any]) -> str:
    return json.dumps(doc, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _kind_label(kind: str) -> str:
    """``lab_run`` -> "Lab run": the root step's label."""
    words = kind.replace("_", " ").strip()
    return words[:1].upper() + words[1:] if words else "Job"


def _parse_ts(value: str | None) -> datetime | None:
    return None if value is None else datetime.fromisoformat(value)


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")
