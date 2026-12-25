"""BackupService: backups taken inside the server process, and the backups
on disk.

``stonks serve`` holds the lake, so a backup from another process can't
open it; this job kind backs up through the server's own lake connection
on the ``lake_write`` lane (never beside an ingest). The scheduler starts
it (``backup`` action); ``POST /api/backups`` returns the job and
``GET /api/backups/jobs/{id}/result`` its :class:`BackupResultView`.

The backups on disk can be listed and verified. A restore through the API
is staged: it verifies the backup and restores it into a new data folder
beside the backups, with migrations applied, and never touches the live
data. Switching to it means stopping every Stonks process first (see
``docs/operations.md``), which a running server can't do to itself.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.reasons import PersonReason, Reason, person_reason
from stonks.app.serialize import UtcDatetime
from stonks.auth.principal import Principal
from stonks.core.progress import step
from stonks.logging import get_logger
from stonks.ops.audit import PRUNE_REASON, BackupAction, Outcome, audit_backup
from stonks.ops.backup import (
    BackupBusyError,
    BackupError,
    DataPaths,
    configured_target,
    copy_gap,
    prepare_backup,
    read_manifest,
    run_configured_backup,
    verify_backup,
)
from stonks.ops.one_at_a_time import running_operation
from stonks.ops.restore import (
    COPY_GAP_WARN_SECONDS,
    RestoreBusyError,
    RestoreError,
    restore_backup,
)
from stonks.scheduling.jobs import SCHEDULER_ACTOR

_log = get_logger("stonks.app.backups")

BACKUP_JOB = "backup"
RESTORE_JOB = "backup_restore"
#: Brings the bar links the next backup starts from up to date. It writes no
#: lake row, so it runs beside ingests, on a lane of its own.
PREPARE_JOB = "backup_prepare"
#: Who a backup nobody asked for by name is audited under (the scheduler's
#: in-process job, a direct call).
SYSTEM_ACTOR = "service:system"
#: The reason of a backup a script asked for without one. A nightly backup
#: never stops on a missing word (as a restore, REQ-OPS-XC-8).
SCRIPT_REASON = "none given (backup from a script)"


class Pausable(Protocol):
    """Work a backup or a restore stops first and starts again after
    (REQ-OPS-XC-14): the in-app backfill."""

    def hold(self, holder: str) -> bool: ...

    def release(self, holder: str) -> None: ...


def restore_phrase(backup_id: str) -> str:
    """What an admin types to confirm a restore."""
    return f"RESTORE {backup_id}"


class BackupStart(BaseModel):
    """``POST /api/backups``: why. A signed-in browser session has to say."""

    model_config = ConfigDict(extra="forbid")

    reason: PersonReason = None


class BackupResultView(BaseModel):
    backup_id: str
    #: Older backups the ``[backup.retention]`` policy removed.
    pruned: list[str]


class PrepareResultView(BaseModel):
    #: Bar files linked for the next backup, and the series that were new or
    #: changed. Zero where a backup cannot reuse links.
    files: int = 0
    series_changed: int = 0


class BackupView(BaseModel):
    id: str
    created_at: UtcDatetime
    #: Sum of the files the manifest lists.
    size_bytes: int


class VerifyView(BaseModel):
    backup_id: str
    ok: bool
    problems: list[str]


class RestoreRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Type ``RESTORE <backup id>`` exactly.
    confirmation: str = Field(max_length=100)
    reason: Reason
    #: Bring back assistant chats purged after the backup (CHAT-PRIV-11).
    #: Off: they are purged again.
    keep_purged_chats: bool = False


class RestoreResultView(BaseModel):
    backup_id: str
    #: The new data folder (lake, state, artifacts) the backup was restored into.
    data_dir: str
    lake_migrations_applied: list[int]
    state_migrations_applied: list[int]
    #: Sessions ended in the restored data: everyone signs in again.
    sessions_ended: int = 0
    #: Account deletions from the live data replayed into the restored data.
    deletions_replayed: int = 0
    #: Books at a broker halted until a reconcile passes.
    halted_portfolios: list[str] = Field(default_factory=list)
    #: What to check after this restore, in plain words (REQ-OPS-BAK-24:
    #: the state DB and the lake were copied far apart).
    warnings: list[str] = Field(default_factory=list)
    #: Minutes between the copy of the state DB and of the lake, when a
    #: restore warns about it (null: close enough, or not recorded).
    copy_gap_minutes: int | None = None
    #: API tokens that still work in the restored data, and tokens revoked
    #: since the backup that were revoked again.
    tokens_working: int = 0
    tokens_revoked: int = 0
    #: Assistant chats purged after the backup that the backup holds, and
    #: whether they were kept (an admin confirmed) or purged again.
    purged_chats_back: int = 0
    purged_chats_kept: bool = False
    #: How to switch the install to the restored data.
    next_steps: list[str]


class BackupService:
    def __init__(
        self, context: AppContext, runner: JobRunner, *, pause: list[Pausable] | None = None
    ) -> None:
        self._ctx = context
        self._runner = runner
        #: Stopped while a backup or a restore runs (REQ-OPS-XC-14).
        self._pause: list[Pausable] = list(pause or [])
        runner.register(BACKUP_JOB, self._handle, lock="lake_write", restart="wait")
        # A restore is never started again by itself after a restart, and
        # never stopped half way by the time limit.
        runner.register(
            RESTORE_JOB,
            self._handle_restore,
            lock="lake_write",
            restart="wait",
            requeue=False,
            time_limited=False,
        )
        # It stops at once for a restart and goes on from the links it made.
        runner.register(
            PREPARE_JOB,
            self._handle_prepare,
            lock="backup_prepare",
            cancellable=True,
            restart="rerun",
        )

    def submit_prepare(self) -> Job:
        """Link the bar files for the next backup while the app works on, so
        the backup an update takes is short (REQ-OPS-CD-18). A preparation
        already under way is returned instead of a second one."""
        for job in self._runner.store.pending([PREPARE_JOB]):
            if self._runner.is_tracked(job.id):
                return job
        return self._runner.submit(PREPARE_JOB, {})

    def submit(
        self,
        *,
        owner_id: str | None = None,
        during_drain: bool = False,
        actor: str | None = None,
        reason: str | None = None,
    ) -> Job:
        """Queue a backup. ``during_drain``: the deploy's own backup, the one
        job a drained app still starts (REQ-OPS-CD-18). ``actor`` is who the
        audit rows name (default: the owner, else the scheduler)."""
        # The deploy's own backup goes on behind one that only waits in the
        # queue (a drain holds it): they never run side by side.
        self._refuse_second(queued_ok=during_drain)
        params = {"actor": actor or _actor_of(owner_id, SCHEDULER_ACTOR)}
        if reason:
            params["reason"] = reason
        return self._runner.submit(BACKUP_JOB, params, owner_id=owner_id, during_drain=during_drain)

    def submit_as(self, body: BackupStart | None, principal: Principal) -> Job:
        """Queue a backup for ``principal``, with the reason on its audit
        row (REQ-QUAL-LIFT-2)."""
        reason = body.reason if body else None
        if not reason and principal.via == "session":
            person_reason(principal, None)
        if not reason and principal.kind == "human":
            reason = SCRIPT_REASON
        return self.submit(owner_id=principal.user_id, actor=principal.actor, reason=reason)

    def running(self, *, queued: bool = True) -> Job | None:
        """The backup or restore job running in this app, or queued to run
        unless ``queued`` is false."""
        for job in self._runner.store.pending([BACKUP_JOB, RESTORE_JOB]):
            if (queued or job.status == "running") and self._runner.is_tracked(job.id):
                return job
        return None

    def _refuse_second(self, *, queued_ok: bool = False) -> None:
        """Only one backup or restore at a time (REQ-OPS-BAK-22): a second
        request is refused with the id of the one under way."""
        job = self.running(queued=not queued_ok)
        if job is None:
            return
        kind = "restore" if job.kind == RESTORE_JOB else "backup"
        what = str(job.params.get("backup_id") or "") if kind == "restore" else ""
        if not what:
            note = running_operation(configured_target(self._ctx.settings).root)
            what = note.id if note is not None and note.kind == kind else ""
        named = f"{what}, job {job.id}" if what else f"job {job.id}"
        raise ConflictError(f"a {kind} is already running ({named}); wait for it to finish")

    @contextlib.contextmanager
    def _paused(self, holder: str) -> Iterator[None]:
        """Stop the backfill for a backup or a restore and start it again
        after, whatever the outcome (REQ-OPS-XC-14)."""
        held = []
        try:
            for work in self._pause:
                try:
                    if work.hold(holder):
                        held.append(work)
                except Exception as exc:  # never stops the backup itself
                    _log.warning("backup.pause_failed", holder=holder, error=str(exc))
            yield
        finally:
            for work in held:
                try:
                    work.release(holder)
                except Exception as exc:
                    _log.warning("backup.resume_failed", holder=holder, error=str(exc))

    def run(
        self,
        *,
        cancel: Callable[[], None] | None = None,
        actor: str = SYSTEM_ACTOR,
        job_id: str | None = None,
        reason: str | None = None,
    ) -> BackupResultView:
        """Back up through the server's lake. ``cancel`` (the job's
        ``check_cancelled``) is called in every loop of the backup, so a
        cancelled job stops in seconds and leaves no backup (P49). The
        backup and each backup it pruned are audited under ``actor``,
        a failed one too (REQ-OPS-BAK-20)."""
        job = {"job_id": job_id} if job_id else {}
        why = {"reason": reason} if reason else {}
        try:
            with self._paused("backup"), self._ctx.lake() as lake:
                result = run_configured_backup(self._ctx.settings, lake=lake, cancel=cancel)
        except BackupBusyError as exc:
            self._audit(actor, "backup.create", None, "failed", {**job, **why, "error": str(exc)})
            raise ConflictError(str(exc)) from None
        except Exception as exc:
            self._audit(actor, "backup.create", None, "failed", {**job, **why, "error": str(exc)})
            raise
        backup_id = result.ref.id
        self._audit(
            actor,
            "backup.create",
            backup_id,
            "succeeded",
            {**job, **why, "pruned": result.pruned},
        )
        for old in result.pruned:
            self._audit(
                actor,
                "backup.prune",
                old,
                "succeeded",
                {**job, "kept": backup_id, "reason": PRUNE_REASON},
            )
        return BackupResultView(backup_id=backup_id, pruned=result.pruned)

    # ---- backups on disk -------------------------------------------------------------

    def list(self) -> list[BackupView]:
        """Backups under the configured target, newest first."""
        target = configured_target(self._ctx.settings)
        out = []
        for ref in target.list():
            try:
                files = read_manifest(target.fetch(ref.id)).get("files", [])
            except BackupError:
                continue
            size = sum(int(f.get("size", 0)) for f in files)
            out.append(BackupView(id=ref.id, created_at=ref.created_at, size_bytes=size))
        return out

    def verify(self, backup_id: str, *, actor: str = SYSTEM_ACTOR) -> VerifyView:
        """Re-check the backup's checksums, schema versions and row counts.
        Audited under ``actor`` (REQ-OPS-BAK-20)."""
        report = verify_backup(self._path(backup_id))
        problems = list(report.problems)
        outcome: Outcome = "succeeded" if report.ok else "failed"
        self._audit(actor, "backup.verify", backup_id, outcome, {"problems": problems[:20]})
        return VerifyView(backup_id=backup_id, ok=report.ok, problems=problems)

    def confirm(self, backup_id: str, *, actor: str = SYSTEM_ACTOR) -> VerifyView:
        """The check a backup job made before it stored ``backup_id``, for the
        update that waits drained: the same files are not read a second time
        (REQ-OPS-CD-18). Audited like :meth:`verify`."""
        self._path(backup_id)
        self._audit(actor, "backup.verify", backup_id, "succeeded", {"checked_by": "backup job"})
        return VerifyView(backup_id=backup_id, ok=True, problems=[])

    def submit_restore(
        self, backup_id: str, request: RestoreRequest, *, owner_id: str | None = None
    ) -> Job:
        """Queue a staged restore. ``request.confirmation`` must be
        :func:`restore_phrase` exactly."""
        if request.confirmation.strip() != restore_phrase(backup_id):
            raise ValidationError(f"type {restore_phrase(backup_id)!r} to restore this backup")
        self._path(backup_id)
        self._refuse_second()
        params = {
            "backup_id": backup_id,
            "actor": _actor_of(owner_id, SYSTEM_ACTOR),
            "reason": request.reason,
            "keep_purged_chats": request.keep_purged_chats,
        }
        return self._runner.submit(RESTORE_JOB, params, owner_id=owner_id)

    def restore(
        self,
        backup_id: str,
        *,
        actor: str = SYSTEM_ACTOR,
        reason: str | None = None,
        keep_purged_chats: bool = False,
    ) -> RestoreResultView:
        """Restore into a new folder beside the backups; audited under
        ``actor`` with the ``reason`` whether it works or not
        (REQ-OPS-BAK-20, REQ-OPS-XC-8)."""
        why = {"reason": reason} if reason else {}
        try:
            source = self._path(backup_id)
            stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
            root = configured_target(self._ctx.settings).root
            data_dir = root / "restores" / f"{backup_id}-{stamp}"
            try:
                with self._paused("restore"):
                    result = restore_backup(
                        source,
                        DataPaths.under(data_dir),
                        deletions_from=Path(self._ctx.settings.state.path),
                        settings=self._ctx.settings,
                        keep_purged_chats=keep_purged_chats,
                    )
            except RestoreBusyError as exc:
                raise ConflictError(str(exc)) from None
            except RestoreError as exc:
                raise ValidationError(str(exc)) from None
        except Exception as exc:
            self._audit(actor, "backup.restore", backup_id, "failed", {**why, "error": str(exc)})
            raise
        self._audit(
            actor, "backup.restore", backup_id, "succeeded", {**why, "data_dir": str(data_dir)}
        )
        return RestoreResultView(
            backup_id=backup_id,
            data_dir=str(data_dir),
            lake_migrations_applied=result.lake_migrations_applied,
            state_migrations_applied=result.state_migrations_applied,
            sessions_ended=result.secured.sessions_ended,
            deletions_replayed=len(result.secured.deletions_replayed),
            tokens_working=result.secured.tokens_working,
            tokens_revoked=result.secured.tokens_revoked,
            purged_chats_back=result.secured.purged_chats_back,
            purged_chats_kept=result.secured.purged_chats_kept,
            halted_portfolios=[h.portfolio_id for h in result.secured.halted],
            warnings=list(result.warnings),
            copy_gap_minutes=_gap_minutes(source) if result.warnings else None,
            next_steps=[
                "Stop every Stonks process (server, scheduler, CLI).",
                f"Point STONKS_DATA_DIR at {data_dir}, or move its files over the live data.",
                "Start Stonks again. Everyone signs in again, and each person gets a notice"
                " that says which of their API tokens still work.",
                "Run the health checks. New buys stay stopped until they pass.",
                *(
                    ["Run a reconcile on each halted book, then an admin clears its halt."]
                    if result.secured.halted
                    else []
                ),
            ],
        )

    # ---- helpers ---------------------------------------------------------------------

    def _path(self, backup_id: str) -> Path:
        try:
            return configured_target(self._ctx.settings).fetch(backup_id)
        except BackupError:
            raise NotFoundError(f"no backup {backup_id!r}") from None

    def _audit(
        self,
        actor: str,
        action: BackupAction,
        backup_id: str | None,
        outcome: Outcome,
        details: dict[str, Any],
    ) -> None:
        audit_backup(
            self._ctx.state,
            actor=actor,
            action=action,
            backup_id=backup_id,
            outcome=outcome,
            details=details,
        )

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> BackupResultView:
        # The backup reports its own steps (state, lake, bars, manifest,
        # verify, prune) under the job's root.
        actor = str(params.get("actor") or SCHEDULER_ACTOR)
        reason = params.get("reason")
        return self.run(
            cancel=ctx.check_cancelled, actor=actor, job_id=ctx.job_id, reason=reason or None
        )

    def _handle_prepare(self, params: dict[str, Any], ctx: JobContext) -> PrepareResultView:
        settings = self._ctx.settings
        with self._ctx.lake() as lake:
            parquet = lake.bar_backend == "parquet"
        if not parquet:
            return PrepareResultView()
        linked = prepare_backup(
            DataPaths.from_settings(settings).bars_root,
            configured_target(settings),
            cancel=ctx.check_cancelled,
        )
        if linked is None:
            return PrepareResultView()
        return PrepareResultView(files=linked.files, series_changed=linked.changed)

    def _handle_restore(self, params: dict[str, Any], ctx: JobContext) -> RestoreResultView:
        backup_id = str(params["backup_id"])
        actor = str(params.get("actor") or SYSTEM_ACTOR)
        with step("restore", "Restoring", detail=backup_id):
            return self.restore(
                backup_id,
                actor=actor,
                reason=params.get("reason"),
                keep_purged_chats=bool(params.get("keep_purged_chats")),
            )


def _gap_minutes(backup: Path) -> int | None:
    """Minutes between the two store copies of ``backup``, when it is past
    the warning threshold."""
    gap = copy_gap(read_manifest(backup))
    if gap is None or gap <= COPY_GAP_WARN_SECONDS:
        return None
    return round(gap / 60)


def _actor_of(owner_id: str | None, default: str) -> str:
    return f"user:{owner_id}" if owner_id else default
