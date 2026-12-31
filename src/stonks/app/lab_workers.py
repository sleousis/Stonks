"""The lab queue over the API, for a lab worker on another machine (14.9).

A worker that shares the server's data folder pulls jobs straight from the
state DB (:mod:`stonks.lab.offload.worker`). A worker on another machine
(``python -m stonks.lab.offload worker --api URL``) cannot: SQLite over a
network is not safe, and the lake is locked by the API. It calls these
methods through ``/api/lab/worker/*`` with a ``lab_worker`` token instead,
and they reuse the same queue logic (:class:`~stonks.lab.offload.queue.LabQueue`):

1. ``register``: add or restart the worker row, and tell it the lease;
2. ``claim``: reap lost jobs, claim the oldest portable job, and hand it
   out with the current snapshot name and the research seed;
3. ``snapshot_archive``: stream that snapshot (the worker caches it);
4. ``heartbeat``: keep the lease, store progress, report a cancel;
5. ``complete``: check and import the research rows the job wrote, store its
   result;
6. ``release``: a stopping worker hands its job back to the queue;
7. ``stop``: mark the worker stopped.

Every method needs :attr:`Permission.LAB_WORKER`.
"""

from __future__ import annotations

import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobProgress, JobRunner
from stonks.app.lab import LAB_RUN_JOB, job_started_by
from stonks.app.serialize import UtcDatetime
from stonks.app.strategy_access import record_job_author
from stonks.auth import Permission, Principal, require
from stonks.ingest.redact import redact_secrets
from stonks.lab.offload.queue import REMOTE_HOST, LabQueue
from stonks.lab.offload.research_sync import (
    AppliedRows,
    ResearchRows,
    WorkerUpload,
    apply_rows,
    build_seed,
    check_classes,
)
from stonks.lab.offload.snapshot import LakeSnapshots
from stonks.lab.offload.transfer import REMOTE_KINDS, iter_snapshot_tar
from stonks.logging import get_logger

_log = get_logger("stonks.app.lab_workers")

#: What a job says when the worker's upload was refused.
REFUSED_UPLOAD = (
    "The lab worker sent a result this server cannot use, so none of it was kept. Check that "
    "both run the same Stonks version, then run it again."
)
#: What a passing run says when its strategy stayed on the worker.
MODEL_LEFT_OUT = (
    "The model was trained on another computer, and only that computer can load it, so the "
    "strategy did not go on trial. Run it again on the server to put it on trial."
)

WORKER_ID_PATTERN = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$"


class WorkerHello(BaseModel):
    worker_id: str = Field(pattern=WORKER_ID_PATTERN)
    host: str = Field(min_length=1, max_length=255)
    pid: int = Field(ge=0)
    cpus: int = Field(ge=1, le=4096)


class WorkerRef(BaseModel):
    worker_id: str = Field(pattern=WORKER_ID_PATTERN)


class WorkerConfig(BaseModel):
    """The server's ``[lab.offload]`` timing, which the worker follows."""

    executor: str
    #: Kinds a remote worker takes (``[lab.offload] kinds`` that need no
    #: server-side files: lab runs and sweeps).
    kinds: list[str]
    heartbeat_seconds: float
    poll_seconds: float
    lease_seconds: float


class WorkerStopped(BaseModel):
    worker_id: str
    stopped: bool


class SnapshotRef(BaseModel):
    """A lake snapshot by folder name; fetch it from
    ``GET /api/lab/worker/snapshots/{name}``."""

    name: str
    created_at: UtcDatetime
    fingerprint: str


class ClaimedJob(BaseModel):
    id: str
    kind: str
    params: dict[str, Any]
    owner_id: str | None
    created_at: UtcDatetime
    snapshot: SnapshotRef
    #: The trial ledger and the active strategies with their artifacts.
    seed: ResearchRows


class ClaimResult(BaseModel):
    #: ``null`` when nothing waits.
    job: ClaimedJob | None = None


class WorkerHeartbeat(BaseModel):
    worker_id: str = Field(pattern=WORKER_ID_PATTERN)
    progress: float = Field(default=0.0, ge=0.0, le=1.0)
    message: str | None = Field(default=None, max_length=500)
    #: The job's progress tree on the worker (docs/design/live-progress.md).
    #: Stored as the job's ``progress_tree``; ``alive_at`` becomes the
    #: server's clock. Older workers leave it out.
    progress_tree: JobProgress | None = None


class HeartbeatReply(BaseModel):
    #: False when the job is no longer this worker's running job (it was
    #: reaped, finished or released): stop it and do not report it.
    running: bool
    cancel_requested: bool


class WorkerOutcome(BaseModel):
    worker_id: str = Field(pattern=WORKER_ID_PATTERN)
    status: Literal["succeeded", "failed", "cancelled"]
    #: The job's result, as the handler returned it, or what a stopped job
    #: found so far (a cancelled sweep's finished rows).
    result: Any = None
    error: str | None = Field(default=None, max_length=20_000)
    #: The raw error of a crash, kept for admins (``Job.error_detail``).
    error_detail: str | None = Field(default=None, max_length=20_000)
    #: Ledger rows, trial matrices and registered strategies the job wrote.
    research: ResearchRows = Field(default_factory=ResearchRows)


def _model_file_classes() -> list[str]:
    """Class paths of the strategies that save a model only the machine that
    fitted it loads (``BaseStrategy.saves_model_file``)."""
    from stonks.lab.catalog import strategy_catalog

    return [
        f"{cls.__module__}:{cls.__name__}"
        for cls in strategy_catalog().values()
        if cls.saves_model_file
    ]


#: A look for lost jobs that comes this many leases after the last one means
#: that this app itself stood still, so an old heartbeat says nothing.
_FROZEN_TIMES = 1.5


class LabWorkerService:
    def __init__(self, context: AppContext, runner: JobRunner) -> None:
        self._ctx = context
        self._runner = runner
        self._up_since = time.monotonic()
        self._stop = threading.Event()
        self._watch: threading.Thread | None = None

    # ---- lost jobs -------------------------------------------------------------

    def reap_lost(self) -> list[str]:
        """Fail the jobs of workers that sent no heartbeat for a lease.
        Nothing until this app has run that long itself: while it was down no
        worker could reach it, and one may hold a finished job."""
        lease = self._offload.lease_seconds
        if time.monotonic() - self._up_since < lease:
            return []
        reaped = self._queue().reap_stale(lease)
        if reaped:
            _log.warning("lab_worker.reaped_lost_jobs", jobs=reaped)
        return reaped

    def start_hosted(self) -> None:
        """Look for lost jobs once per lease from now on, so the job of the
        only worker ends too when that worker never comes back."""
        if self._watch is not None:
            return
        self._stop.clear()
        self._watch = threading.Thread(target=self._look, name="stonks-lab-lost-jobs", daemon=True)
        self._watch.start()

    def stop_hosted(self) -> None:
        self._stop.set()
        watch, self._watch = self._watch, None
        if watch is not None:
            watch.join(timeout=5)

    def _look(self) -> None:
        looked = time.time()
        while not self._stop.wait(lease := self._offload.lease_seconds):
            slept = time.time() - looked > lease * _FROZEN_TIMES
            looked = time.time()
            if slept:  # the PC slept or the clock jumped: nobody could beat, so begin again
                self._up_since = time.monotonic()
                _log.info("lab_worker.look_skipped", reason="this app was not running for a while")
                continue
            try:
                self.reap_lost()
            except Exception as exc:  # a locked database: the next look tries again
                _log.warning("lab_worker.reap_failed", error=str(exc))

    @property
    def _offload(self) -> Any:
        return self._ctx.settings.lab.offload

    def _queue(self) -> LabQueue:
        return LabQueue(self._ctx.settings.state.path)

    def _snapshots(self) -> LakeSnapshots:
        offload = self._offload
        return LakeSnapshots(
            offload.snapshot_root(self._ctx.settings.lake.path), keep=offload.keep_snapshots
        )

    def config(self) -> WorkerConfig:
        offload = self._offload
        return WorkerConfig(
            executor=offload.executor,
            kinds=[k for k in offload.kinds if k in REMOTE_KINDS],
            heartbeat_seconds=offload.heartbeat_seconds,
            poll_seconds=offload.poll_seconds,
            lease_seconds=offload.lease_seconds,
        )

    # ---- worker lifecycle ------------------------------------------------------

    def register(self, principal: Principal, hello: WorkerHello) -> WorkerConfig:
        require(principal, Permission.LAB_WORKER)
        self._queue().register_worker(
            hello.worker_id, host=f"{REMOTE_HOST}{hello.host}", pid=hello.pid, cpus=hello.cpus
        )
        _log.info("lab_worker.remote_registered", worker_id=hello.worker_id, actor=principal.actor)
        return self.config()

    def stop(self, principal: Principal, worker_id: str) -> WorkerStopped:
        require(principal, Permission.LAB_WORKER)
        self._queue().stop_worker(worker_id)
        _log.info("lab_worker.remote_stopped", worker_id=worker_id)
        return WorkerStopped(worker_id=worker_id, stopped=True)

    # ---- jobs --------------------------------------------------------------------

    def claim(self, principal: Principal, worker_id: str) -> ClaimResult:
        require(principal, Permission.LAB_WORKER)
        queue = self._queue()
        offload = self._offload
        self.reap_lost()
        queue.beat_worker(worker_id, None)
        kinds = self.config().kinds
        job_id = queue.claim_next(
            worker_id,
            kinds,
            portable_only=True,
            server_first=_model_file_classes(),
            lease_seconds=offload.lease_seconds,
            max_running_per_owner=self._ctx.settings.lab.fairness.max_running,
        )
        if job_id is None:
            return ClaimResult()
        store = self._runner.store
        info = self._snapshots().current()
        if info is None:
            store.finish(job_id, "failed", error="no lake snapshot for the lab worker to read")
            queue.worker_done(worker_id, "failed")
            _log.error("lab_worker.no_snapshot", job_id=job_id, worker_id=worker_id)
            return ClaimResult()
        try:
            with self._ctx.state() as state:
                seed = build_seed(state, self._ctx.settings.registry.artifacts_dir)
            job = store.get(job_id)
        except Exception:
            queue.release(job_id, worker_id)  # let a later claim try again
            raise
        queue.beat_worker(worker_id, job_id)
        _log.info("lab_worker.remote_claimed", job_id=job_id, worker_id=worker_id)
        return ClaimResult(
            job=ClaimedJob(
                id=job.id,
                kind=job.kind,
                params=job.params,
                owner_id=job.owner_id,
                created_at=job.created_at,
                snapshot=SnapshotRef(
                    name=info.directory.name,
                    created_at=info.created_at,
                    fingerprint=info.fingerprint,
                ),
                seed=seed,
            )
        )

    def heartbeat(self, principal: Principal, job_id: str, beat: WorkerHeartbeat) -> HeartbeatReply:
        require(principal, Permission.LAB_WORKER)
        queue = self._queue()
        running = queue.is_running_on(job_id, beat.worker_id)
        cancel = queue.cancel_requested(job_id)
        if running:
            queue.heartbeat(job_id, beat.worker_id)
            # Written only while no cancel is flagged, so the
            # "cancellation requested" message is never overwritten.
            tree = None
            if beat.progress_tree is not None:
                tree = beat.progress_tree.model_dump(mode="json")
            queue.worker_progress(job_id, beat.worker_id, beat.progress, beat.message, tree)
        queue.beat_worker(beat.worker_id, job_id if running else None)
        return HeartbeatReply(running=running, cancel_requested=cancel)

    def complete(self, principal: Principal, job_id: str, outcome: WorkerOutcome) -> Job:
        """Import what the job wrote, then store its final status. A job that
        is no longer this worker's running job is a :class:`ConflictError`,
        and nothing is written. An upload the server refuses (a class it does
        not know, an id that is taken) fails the job, so it never waits for a
        worker that will not come back."""
        require(principal, Permission.LAB_WORKER)
        queue = self._queue()
        if not queue.is_running_on(job_id, outcome.worker_id):
            raise ConflictError(f"job {job_id} is not running on worker {outcome.worker_id}")
        kind = self._runner.store.get(job_id).kind
        try:
            applied, result = self._take(job_id, kind, outcome)
        except (ValidationError, ConflictError) as exc:
            self._runner.store.finish(job_id, "failed", error=REFUSED_UPLOAD, error_detail=str(exc))
            queue.worker_done(outcome.worker_id, "failed")
            _log.warning("lab_worker.upload_refused", job_id=job_id, worker_id=outcome.worker_id)
            raise
        secrets = self._runner.secrets()
        error, detail = (
            None if text is None else redact_secrets(text, secrets)
            for text in (outcome.error, outcome.error_detail)
        )
        status = outcome.status
        if applied.left_out and isinstance(result, dict) and result.get("verdict") == "pass":
            self._runner.store.set_progress(job_id, 1.0, MODEL_LEFT_OUT)
        self._runner.store.finish(job_id, status, result=result, error=error, error_detail=detail)
        queue.worker_done(outcome.worker_id, status)
        _log.info(
            "lab_worker.remote_finished",
            job_id=job_id,
            worker_id=outcome.worker_id,
            outcome=status,
            lab_runs=applied.lab_runs,
            strategies=applied.strategies,
        )
        return self._runner.store.get(job_id)

    def _take(self, job_id: str, kind: str, outcome: WorkerOutcome) -> tuple[AppliedRows, Any]:
        """Check and store what the job wrote. What was written, and the
        job's result as this server knows it (a cancelled sweep keeps the
        rows that finished)."""
        result = outcome.result
        run = result if kind == LAB_RUN_JOB and isinstance(result, dict) else None
        if run and run.get("class_path") is not None:
            check_classes([run["class_path"]])
        with self._ctx.state() as state:
            applied = apply_rows(
                state,
                self._ctx.settings.registry.artifacts_dir,
                outcome.research,
                upload=WorkerUpload(job_id=job_id, started_by=job_started_by(state, job_id)),
            )
            record_job_author(state, self._ctx.registry_on(state), job_id, applied.strategies)
            own_runs = {
                str(r["id"])
                for r in state.sql("SELECT id FROM lab_runs WHERE job_id = ?", [job_id])
            }
        if not run:
            return applied, result
        # the result names only what this job brought and the server took
        sent = {str(s.get("id")) for s in outcome.research.strategies}
        if run.get("registered_strategy_id") not in sent - applied.left_out:
            run = {**run, "registered_strategy_id": None}
        if run.get("run_id") not in own_runs - applied.left_out:
            run = {**run, "fitted_sha256": None}
        return applied, run

    def release(self, principal: Principal, job_id: str, worker_id: str) -> Job:
        """Put a stopping worker's running job back in the queue. A job a
        user asked to cancel ends ``cancelled`` instead."""
        require(principal, Permission.LAB_WORKER)
        queue = self._queue()
        if queue.release(job_id, worker_id):
            _log.info("lab_worker.job_requeued", job_id=job_id, reason="worker stopping")
        elif queue.is_running_on(job_id, worker_id):  # a cancel was requested
            self._runner.store.finish(job_id, "cancelled", error="cancelled while running")
            queue.worker_done(worker_id, "cancelled")
        else:
            raise ConflictError(f"job {job_id} is not running on worker {worker_id}")
        return self._runner.store.get(job_id)

    # ---- data --------------------------------------------------------------------

    def snapshot_archive(self, principal: Principal, name: str) -> Iterator[bytes]:
        """Snapshot ``name`` as a tar stream, held against pruning while it
        is sent."""
        require(principal, Permission.LAB_WORKER)
        snapshots = self._snapshots()
        info = snapshots.get(name)
        if info is None:
            raise NotFoundError(f"no lake snapshot {name!r}")

        def stream() -> Iterator[bytes]:
            with snapshots.hold(info, f"download-{uuid.uuid4().hex[:12]}"):
                yield from iter_snapshot_tar(snapshots, info)

        return stream()
