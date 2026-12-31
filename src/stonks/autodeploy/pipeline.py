"""One deploy, step by step (docs/design/auto-deploy.md section 6), plus the
restart and the manual rollback that share its drain and swap, and the
recovery from the step journal (REQ-OPS-CD-34).

Every step writes the journal before and after it runs. Nothing is killed:
a busy app defers the deploy, and a release that fails its gate is rolled
back (no migration) or left stopped (failed-down).
"""

from __future__ import annotations

import contextlib
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from stonks.autodeploy.app_client import AppClient, AppRefused, AppUnavailable, BackupFailed
from stonks.autodeploy.backup_verify import DiskVerifier, Verify
from stonks.autodeploy.contract import (
    APP_ENV_FILE,
    DEPLOY_HOME_ENV,
    DEVCHECKOUT_SHA,
    Blocker,
    CommitRef,
    DeployNotice,
    DeployPhase,
    DrainOrigin,
    HistoryRecord,
    LauncherStatus,
    Migrations,
    NoticeKind,
    ReleasePointer,
    ResumeReport,
    Trigger,
)
from stonks.autodeploy.control import DeployLock, LockBusy
from stonks.autodeploy.files import links_in_home, write_json
from stonks.autodeploy.gate import GateResult, HealthGate, new_migrations
from stonks.autodeploy.guards import HeavyLockTimeout, resource_blockers
from stonks.autodeploy.history import History, left_by_rollback, left_by_rollback_reason
from stonks.autodeploy.holds import held_backups
from stonks.autodeploy.journal import Journal, Step
from stonks.autodeploy.notices import Notifier, notice_text
from stonks.autodeploy.rehearsal import Rehearsal, RehearsalResult
from stonks.autodeploy.release import BuildFailed, Mirror, ReleaseBuilder
from stonks.autodeploy.retry import BackupRetryStore, RetryStore, RollbackRetry, retry_wait
from stonks.autodeploy.rollback import Rollback
from stonks.autodeploy.runner import RunnerError
from stonks.autodeploy.selfupdate import SelfUpdate, installer_changed
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.snapshot import (
    BackupScope,
    SnapshotFailed,
    backup_scope,
    prune_snapshots,
    take_state_snapshot,
)
from stonks.autodeploy.swap import Swapper
from stonks.autodeploy.system import Clock, SystemProbe

#: Readiness blockers Deploy now may wait through (the drain waits for
#: them); every other kind always defers (trading, restore, the engine).
SOFT_BLOCKERS = frozenset({"lab_run", "job"})

RunKind = Literal["deploy", "restart", "rollback"]

#: The start of the label of the blocker an app still starting gives. A
#: deploy waits for it (bounded) instead of switching under it.
STARTING_LABEL = "The app is still starting"
#: How often the drain step looks again while the app starts.
STARTING_POLL_SECONDS = 5.0
#: A backup prepared this recently is not prepared again before the next
#: drain: what was written since is a small part of it.
PREPARED_FOR = timedelta(minutes=30)


@dataclass
class DeployRequest:
    sha: str
    trigger: Trigger = "auto"
    actor: str | None = None
    reason: str | None = None
    #: Deploy now: lab-type jobs may park at their next checkpoint (CD-11).
    force_jobs: bool = False
    merged_at: datetime | None = None


@dataclass
class Deferred:
    """Not now: what blocks, in words. Nothing was stopped."""

    blockers: list[Blocker]
    reason: str
    sha: str | None = None
    #: The drain was tried and lifted (CD-56): admins are told what still runs.
    drain_tried: bool = False
    #: The app was asked to exit and did not: admins are always told (CD-19).
    exit_failed: bool = False

    @property
    def hard(self) -> bool:
        return any(b.hard for b in self.blockers)


@dataclass
class Done:
    """A finished attempt: its history record, and whether the deployer
    should hand over to a new copy of itself."""

    record: HistoryRecord
    self_update: bool = False
    notes: list[str] = field(default_factory=list)


Outcome = Done | Deferred


@dataclass
class _Run:
    kind: RunKind
    deploy_id: str
    started: datetime
    ref: CommitRef
    trigger: Trigger
    actor: str | None
    old: ReleasePointer | None
    merged_at: datetime | None = None
    backup_id: str | None = None
    exit_at: datetime | None = None


@dataclass
class _Switch:
    """The app was drained, backed up, exited and the pointers switched."""

    backup_id: str | None
    exit_at: datetime
    baseline: int | None


def write_app_env(home: Path, settings: DeploySettings) -> None:
    """``bin/app-env.json`` for ``run-app.ps1``: non-secret settings only.
    The launcher reads the secrets from the env file itself."""
    env = dict(settings.app_env)
    env["STONKS_DATA_DIR"] = str(settings.data_dir)
    env[DEPLOY_HOME_ENV] = str(home)
    write_json(
        home / APP_ENV_FILE,
        {
            "env": env,
            "env_file": str(settings.env_file),
            "log": str(settings.log_path()),
            "host": settings.host,
            "port": settings.port,
        },
    )


class Pipeline:
    def __init__(
        self,
        *,
        home: Path,
        settings: DeploySettings,
        clock: Clock,
        probe: SystemProbe,
        mirror: Mirror,
        builder: ReleaseBuilder,
        rehearsal: Rehearsal,
        app: AppClient,
        swapper: Swapper,
        gate: HealthGate,
        rollback: Rollback,
        notifier: Notifier,
        history: History,
        journal: Journal,
        lock: DeployLock,
        selfupdate: SelfUpdate,
        on_phase: Callable[[DeployPhase, str | None, CommitRef | None], None] | None = None,
    ) -> None:
        self.home = home
        self.s = settings
        self.clock = clock
        self.probe = probe
        self.mirror = mirror
        self.builder = builder
        self.rehearsal = rehearsal
        self.app = app
        self.swapper = swapper
        self.gate = gate
        self.rollback = rollback
        self.notifier = notifier
        self.history = history
        self.journal = journal
        self.lock = lock
        self.selfupdate = selfupdate
        self._on_phase = on_phase
        self._rehearsed: set[str] = set()
        #: What each built release needs copied before the swap, so a deploy
        #: put off for it stops before the build the next time.
        self._scopes: dict[str, BackupScope] = {}
        #: A rollback whose previous release failed its gate too (CD-21).
        self.retries = RetryStore(home)
        #: The last backup failed: no drain for another one yet (CD-18).
        self.backup_retries = BackupRetryStore(home)
        self._prepared_at: datetime | None = None

    # ---- helpers -------------------------------------------------------------------

    def _phase(self, phase: DeployPhase, run: _Run | None) -> None:
        if run is not None:
            self.lock.step(phase)
        if self._on_phase is not None:
            self._on_phase(phase, run.deploy_id if run else None, run.ref if run else None)

    def _step(self, run: _Run, step: Step, event: str = "start", **data: Any) -> None:
        self.journal.write(run.deploy_id, step, event, self.clock.now(), **data)  # type: ignore[arg-type]

    def _notice(
        self,
        run: _Run,
        kind: NoticeKind,
        reason: str | None = None,
        *,
        resume: ResumeReport | None = None,
        extra: str | None = None,
        critical: bool = False,
    ) -> None:
        self.notifier.send(
            DeployNotice(
                deploy_id=run.deploy_id,
                kind=kind,
                sha=run.ref.sha,
                pr=run.ref.pr,
                title=run.ref.title,
                reason=reason,
                text=notice_text(kind, run.ref, reason, resume, extra),
                resume=resume,
                critical=critical,
            )
        )

    def _record(
        self, run: _Run, result: str, reason: str | None = None, **extra: Any
    ) -> HistoryRecord:
        now = self.clock.now()
        record = HistoryRecord(
            id=run.deploy_id,
            sha=run.ref.sha,
            pr=run.ref.pr,
            title=run.ref.title,
            trigger=run.trigger,
            actor=run.actor,
            merged_at=run.merged_at,
            started_at=run.started,
            ended_at=now,
            duration_s=(now - run.started).total_seconds(),
            result=result,  # type: ignore[arg-type]
            reason=reason,
            backup_id=run.backup_id,
            from_sha=run.old.sha if run.old and run.old.sha != DEVCHECKOUT_SHA else None,
            kind=run.kind,
            **extra,
        )
        self.history.append(record)
        self.journal.finish(run.deploy_id, now, result, reason)
        if result in ("deployed", "rolled_back"):
            self.retries.clear()
        if result == "deployed":
            self.backup_retries.clear()  # another version takes the next backup
        self._phase("failed_down" if result == "failed_down" else "idle", None)
        return record

    def _new_run(self, kind: RunKind, ref: CommitRef, trigger: Trigger, actor: str | None) -> _Run:
        now = self.clock.now()
        prefix = {"deploy": "dep", "restart": "rst", "rollback": "rbk"}[kind]
        return _Run(
            kind=kind,
            deploy_id=f"{prefix}-{now:%Y%m%d-%H%M%S}-{ref.sha[:7]}",
            started=now,
            ref=ref,
            trigger=trigger,
            actor=actor,
            old=self.swapper.pointers.current(),
        )

    def _locked(self, run: _Run, body: Callable[[], Outcome]) -> Outcome:
        try:
            note = self.lock.acquire(run.deploy_id, run.started)
        except LockBusy as exc:
            return Deferred(
                [Blocker(kind="lock", label=str(exc), since=run.started)], str(exc), run.ref.sha
            )
        try:
            if note:
                self._step(run, "plan", "end", note=note)
            return body()
        finally:
            self.lock.release()

    def _memory_terms(self, *, build: bool) -> dict[str, Any]:
        """The memory gate's terms: the old app's memory comes back at the
        swap, and a build needs its own share above the floor now."""
        s = self.s
        terms: dict[str, Any] = {
            "app_host": s.host,
            "app_port": s.port,
            "margin_gb": s.memory_margin_gb,
        }
        if build:
            terms["build_gb"] = s.build_memory_gb
            terms["floor_gb"] = s.memory_floor_gb
        return terms

    def worst_case_seconds(self, backup: BackupScope = "full") -> float:
        """The longest a deploy can keep the app from trading: drain, exit,
        start and gate, and for a ``full`` backup (a lake migration) the
        hours that copy and its check may take."""
        s = self.s
        worst = (
            s.drain_deadline_seconds
            + s.exit_wait_seconds
            + s.db_init_timeout_seconds
            + s.health_timeout_seconds
            + s.gate_stable_seconds
        )
        if backup == "full":
            worst += s.backup_timeout_seconds + s.backup_verify_timeout_seconds
        return float(worst)

    def _readiness_blockers(
        self, *, manual: bool, backup: BackupScope
    ) -> tuple[bool, list[Blocker]]:
        """``(app_up, blockers)``. A running app that does not answer
        readiness within the timeout is busy (CD-9). ``backup`` is what this
        run copies before the swap."""
        if not self.app.health():
            if self.swapper.port_free():
                starting = self._starting_blocker()
                return False, [starting] if starting is not None else []
            return True, [
                Blocker(
                    kind="app_unavailable",
                    label="The app holds its port but does not answer.",
                    since=self.clock.now(),
                )
            ]
        try:
            ready = self.app.readiness()
        except (AppUnavailable, AppRefused) as exc:
            return True, [
                Blocker(
                    kind="app_unavailable",
                    label=f"The app did not answer readiness: {exc}",
                    since=self.clock.now(),
                )
            ]
        blockers: list[Blocker] = []
        fire = ready.next_trading_fire_at
        worst = self.worst_case_seconds(backup)
        if fire is not None and fire - self.clock.now() <= timedelta(seconds=worst):
            # The app's own lead is short; a whole deploy must fit before it
            # (review finding 8).
            blockers.append(
                Blocker(
                    kind="trading_due",
                    label=(
                        f"A trading job is due at {fire:%H:%M} UTC, sooner than a whole update"
                        f" could take ({round(worst / 60)} min)."
                    ),
                    hard=True,
                    since=self.clock.now(),
                )
            )
        for blocker in ready.blockers:
            soft = blocker.kind in SOFT_BLOCKERS and not blocker.hard
            if soft and manual:
                continue
            blockers.append(blocker)
        return True, blockers

    def _starting_blocker(self) -> Blocker | None:
        """An app that does not answer and leaves its port free while its
        launcher runs (``db init``, or ``serve`` before the port is bound)
        is starting, not down. Switching the pointer under it changes
        nothing: the launcher reads ``current.json`` only once that app
        exits, so the gate would wait for a release nobody starts."""
        if self.swapper.stopped():
            return None
        launcher = self.swapper.launcher()
        if launcher is None or launcher.phase not in ("db_init", "serving"):
            return None
        try:
            alive = self.swapper.runner.running()
        except RunnerError:
            alive = True  # unknown: wait rather than switch under it
        if not alive:
            return None  # a stale file: nothing runs, the launcher is started
        step = "its database check (db init)" if launcher.phase == "db_init" else "its server"
        minutes = max(0, round((self.clock.now() - launcher.at).total_seconds() / 60))
        return Blocker(
            kind="app_unavailable",
            label=(
                f"{STARTING_LABEL} ({step} since {launcher.at:%H:%M} UTC, {minutes} min);"
                " the update waits until it serves, then restarts it."
            ),
            since=launcher.at,
        )

    def _wait_while_starting(
        self,
        run: _Run,
        manual: bool,
        backup: BackupScope,
        app_up: bool,
        blockers: list[Blocker],
    ) -> tuple[bool, list[Blocker]]:
        """Wait, bounded, while the only blocker is an app still starting,
        then look again (the drain follows once it serves)."""
        limit = float(self.s.db_init_timeout_seconds + self.s.health_timeout_seconds)
        waited = 0.0
        while (
            waited < limit and len(blockers) == 1 and blockers[0].label.startswith(STARTING_LABEL)
        ):
            if waited == 0:
                self._step(run, "readiness", "start", waiting=blockers[0].label)
            self.clock.sleep(STARTING_POLL_SECONDS)
            waited += STARTING_POLL_SECONDS
            app_up, blockers = self._readiness_blockers(manual=manual, backup=backup)
        return app_up, blockers

    def _defer(self, run: _Run, blockers: list[Blocker], **extra: Any) -> Deferred:
        """Put the run off: its reason goes into the journal and the status."""
        reason = blockers[0].label
        self._step(
            run, "readiness", "fail", blockers=[b.label for b in blockers], reason=reason, **extra
        )
        self.journal.finish(run.deploy_id, self.clock.now(), "deferred", reason)
        return Deferred(blockers, reason, run.ref.sha)

    # ---- the deploy ------------------------------------------------------------------

    def deploy(self, req: DeployRequest) -> Outcome:
        try:
            details = self.mirror.details(req.sha)
            ref = CommitRef(sha=req.sha, pr=details.pr, title=details.title)
            merged = req.merged_at or details.committed_at
        except BuildFailed:
            ref, merged = CommitRef(sha=req.sha), req.merged_at
        run = self._new_run("deploy", ref, req.trigger, req.actor)
        run.merged_at = merged
        return self._locked(run, lambda: self._deploy(run, req))

    def _deploy(self, run: _Run, req: DeployRequest) -> Outcome:
        s = self.s
        # Guards before the build (CD-12, CD-14, CD-16).
        blockers = resource_blockers(
            self.probe,
            disk_path=self.home,
            min_memory_gb=s.min_free_memory_gb,
            min_disk_gb=s.min_free_disk_gb,
            now=self.clock.now(),
            **self._memory_terms(build=True),
        )
        if not blockers and s.backups_root().anchor != self.home.anchor:
            # The backup lands on its own drive: it needs room too (finding 19).
            blockers = resource_blockers(
                self.probe,
                disk_path=s.backups_root(),
                min_memory_gb=0,
                min_disk_gb=s.min_free_disk_gb,
                now=self.clock.now(),
            )
        if blockers:
            return Deferred(blockers, blockers[0].label, run.ref.sha)
        # A cheap look first: while the app is busy, build nothing (the
        # check repeats every pass while the deploy is put off). Only a built
        # release says whether it needs the long backup, so the first look
        # assumes none and the one before the drain knows.
        _, early = self._readiness_blockers(
            manual=req.trigger == "manual", backup=self._scopes.get(run.ref.sha, "none")
        )
        if early:
            return Deferred(early, early[0].label, run.ref.sha)
        if not s.env_file.is_file():
            self._step(run, "plan", "fail", sha=run.ref.sha)
            reason = f"the env file {s.env_file} is missing or unreadable"
            self._notice(run, "failed", reason, critical=True)
            return Done(self._record(run, "aborted", reason))
        links = links_in_home(self.home)
        if links:
            # A recursive delete (pruning) could follow a link into a live
            # folder, so a home that holds one installs nothing (CD-37).
            self._step(run, "plan", "fail", sha=run.ref.sha)
            names = ", ".join(str(p) for p in links[:3])
            reason = (
                f"the deploy home holds a link ({names}); replace it with a plain"
                " folder or file, never a junction or symlink"
            )
            self._notice(run, "failed", reason, critical=True)
            return Done(self._record(run, "aborted", reason))
        self._step(
            run,
            "plan",
            sha=run.ref.sha,
            kind=run.kind,
            trigger=run.trigger,
            actor=run.actor,
            old=run.old.model_dump(mode="json") if run.old else None,
            merged_at=run.merged_at.isoformat() if run.merged_at else None,
        )

        # Build and rehearse while the old release serves (CD-15, CD-17).
        self._phase("building", run)
        self._step(run, "build")
        try:
            info = self.builder.build(run.ref.sha)
        except (BuildFailed, HeavyLockTimeout, OSError) as exc:
            self._step(run, "build", "fail", error=str(exc)[:300])
            self._notice(run, "failed", f"the build failed: {exc}")
            return Done(self._record(run, "aborted", f"build failed: {exc}"))
        release = self.builder.pointer(info)
        refused = self._downgrade(run, release)
        if refused is not None:
            self._step(run, "build", "fail", error=refused)
            self._notice(run, "failed", refused)
            return Done(self._record(run, "aborted", refused))
        self._step(run, "build", "end", release=release.model_dump(mode="json"))
        self._phase("rehearsing", run)
        self._step(run, "rehearse")
        if run.ref.sha in self._rehearsed:
            rehearsed = RehearsalResult(True)
        else:
            rehearsed = self.rehearsal.run(Path(release.path), run.ref.sha)
        if rehearsed.ok:
            # A deploy put off after its rehearsal does not rehearse again.
            self._rehearsed.add(run.ref.sha)
        else:
            self._step(run, "rehearse", "fail", error=rehearsed.reason)
            self._notice(run, "failed", f"the rehearsal failed: {rehearsed.reason}")
            return Done(self._record(run, "aborted", f"rehearsal failed: {rehearsed.reason}"))
        self._step(run, "rehearse", "end")

        scope = backup_scope(release.migrations, run.old.migrations if run.old else None)
        self._scopes[run.ref.sha] = scope
        outcome = self._drain_and_switch(
            run,
            release,
            origin="deploy",
            backup=scope,
            manual=req.trigger == "manual",
            long_jobs="checkpoint" if req.force_jobs else s.long_jobs,
        )
        if isinstance(outcome, (Deferred, Done)):
            return outcome
        return self._after_swap(run, release, outcome)

    def _drain_and_switch(
        self,
        run: _Run,
        target: ReleasePointer,
        *,
        origin: DrainOrigin,
        backup: BackupScope,
        manual: bool,
        long_jobs: str | None,
    ) -> _Switch | Deferred | Done:
        s = self.s
        self._phase("draining", run)
        self._step(run, "readiness")
        app_up, blockers = self._readiness_blockers(manual=manual, backup=backup)
        app_up, blockers = self._wait_while_starting(run, manual, backup, app_up, blockers)
        if blockers:
            return self._defer(run, blockers)
        memory = resource_blockers(
            self.probe,
            disk_path=self.home,
            min_memory_gb=s.min_free_memory_gb,
            min_disk_gb=0,
            now=self.clock.now(),
            **self._memory_terms(build=False),
        )
        if memory:
            return self._defer(run, memory)
        if app_up and backup == "full":
            # The slow part first, while the app still works (CD-18). That
            # can take a while, so look again before the drain.
            failed = self._prepare_backup(run)
            if failed is not None:
                return failed
            self._phase("draining", run)
            app_up, blockers = self._readiness_blockers(manual=manual, backup=backup)
            if blockers:
                return self._defer(run, blockers)
        self._step(run, "readiness", "end", app_up=app_up)

        # Warn, drain (CD-10, CD-30, section 12). ``hold`` goes on only just
        # before the exit request (finding 21): an app that crashes while it
        # drains is started again by its launcher at once.
        before = self.swapper.launcher()
        baseline = before.start_count if before else None
        backup_id: str | None = None
        if not app_up:
            refused = self._down_app_refusal(before, backup=backup != "none")
            if refused is not None:
                return self._defer(run, [refused])
        if app_up:
            banner_at: datetime | None = None
            with contextlib.suppress(AppUnavailable, AppRefused):
                self.app.banner(s.banner_seconds)
                banner_at = self.clock.now()
            if run.kind == "deploy":
                self._notice(run, "started")
            self._step(run, "drain")
            drained = self.swapper.drain(
                reason=f"{run.kind} {run.ref.sha[:7]}",
                deploy_id=run.deploy_id,
                origin=origin,
                long_jobs=long_jobs,
            )
            if not drained.drained:
                self.swapper.hold_off()
                self._step(run, "drain", "fail", reason=drained.reason)
                label = f"The restart was put off: {drained.reason}. Nothing was stopped."
                self.journal.finish(run.deploy_id, self.clock.now(), "deferred", label)
                return Deferred(
                    [Blocker(kind="drain", label=label, since=self.clock.now())],
                    drained.reason or "the drain did not finish",
                    run.ref.sha,
                    drain_tried=True,
                )
            self._step(run, "drain", "end", drain_id=drained.status.id if drained.status else None)

            # Backup through the app, the one job a drain lets start (CD-18,
            # CD-62), when the release migrates the lake. State-only
            # migrations get a snapshot once the app is stopped (below).
            if backup == "full":
                self._phase("backing_up", run)
                self._step(run, "backup")
                try:
                    backup_id = self.app.backup(
                        self.clock,
                        drain_id=drained.status.id if drained.status else None,
                        timeout_s=s.backup_timeout_seconds,
                        stall_s=s.backup_stall_seconds,
                        on_wait=lambda: self._phase("backing_up", run),
                        verify=self._disk_verifier(),
                    )
                except BackupFailed as exc:
                    self.swapper.undrain("the backup before the update failed")
                    self.swapper.hold_off()
                    return self._backup_failed(run, str(exc))
                self.backup_retries.clear()
                self._prepared_at = None  # the backup took the prepared links
                run.backup_id = backup_id
                self._step(run, "backup", "end", backup_id=backup_id)

            # Signed-in people see the banner about a minute before the app
            # goes away, even when the drain was quick (CD-30).
            if banner_at is not None:
                left = s.banner_seconds - (self.clock.now() - banner_at).total_seconds()
                if left > 0:
                    self.clock.sleep(left)

            # The drained app exits by itself (CD-19, CD-54).
            self._phase("swapping", run)
            self._step(run, "swap")
            exited = self.swapper.exit_and_wait()
            if not exited.exited:
                self.swapper.hold_off()
                self._step(run, "swap", "fail", reason=exited.reason)
                self.journal.finish(
                    run.deploy_id,
                    self.clock.now(),
                    "deferred",
                    f"The app did not exit: {exited.reason}",
                )
                return Deferred(
                    [
                        Blocker(
                            kind="drain",
                            label=f"The app did not exit: {exited.reason}",
                            since=self.clock.now(),
                        )
                    ],
                    exited.reason or "the app did not exit",
                    run.ref.sha,
                    drain_tried=True,
                    exit_failed=True,
                )
            exit_at = exited.requested_at or self.clock.now()
        else:
            # The app is down (failed-down or crash-looping): nothing to
            # drain; the launcher waits while the pointer moves.
            self.swapper.hold_on()
            self._phase("swapping", run)
            self._step(run, "swap")
            exit_at = self.clock.now()

        if backup == "state":
            # The app is stopped and ``hold`` is on: copy the state DB.
            self._phase("backing_up", run)
            self._step(run, "backup")
            try:
                backup_id = self._take_snapshot(run)
            except SnapshotFailed as exc:
                # The pointers never moved: the launcher starts the running
                # release again and the work it parked resumes.
                self.swapper.hold_off()
                self.swapper.start_if_needed()
                self._step(run, "backup", "fail", error=str(exc))
                self._notice(run, "failed", str(exc))
                return Done(self._record(run, "aborted", str(exc)))
            run.backup_id = backup_id
            self._step(run, "backup", "end", backup_id=backup_id)

        new = target.model_copy(update={"since": self.clock.now(), "await_release": run.deploy_id})
        # The intent first (finding 12): a crash between here and the end
        # line is resumed from the pointers the journal names.
        self._step(
            run,
            "swap",
            "start",
            intent=new.model_dump(mode="json"),
            old=run.old.model_dump(mode="json") if run.old else None,
        )
        self.swapper.pointers.switch(new, run.old)
        write_app_env(self.home, s)
        if run.kind != "restart":
            self.swapper.stop_off()  # fix forward out of failed-down (section 7)
        self._step(
            run,
            "swap",
            "end",
            release=new.model_dump(mode="json"),
            backup_id=backup_id,
            exit_at=exit_at.isoformat(),
            baseline=baseline,
        )
        self.swapper.hold_off()
        self.swapper.start_if_needed()
        run.exit_at = exit_at
        return _Switch(backup_id, exit_at, baseline)

    def _prepare_backup(self, run: _Run) -> Done | None:
        """The slow part of the backup, made by the app while it still works.
        ``None`` to go on with the drain. If it fails the drained backup would
        fail too, so the app is never drained for it."""
        now = self.clock.now()
        if self._prepared_at is not None and now - self._prepared_at < PREPARED_FOR:
            return None
        self._phase("backing_up", run)
        self._step(run, "backup", stage="prepare")
        try:
            prepared = self.app.prepare_backup(
                self.clock,
                timeout_s=self.s.backup_prepare_timeout_seconds,
                stall_s=self.s.backup_stall_seconds,
                on_wait=lambda: self._phase("backing_up", run),
            )
        except BackupFailed as exc:
            return self._backup_failed(run, str(exc))
        if prepared:
            self._prepared_at = self.clock.now()
        self._step(run, "backup", "end", stage="prepare", supported=prepared)
        return None

    def _backup_failed(self, run: _Run, reason: str) -> Done:
        """Abort, and leave the app alone for a while: the next merge would
        meet the same backup (CD-18)."""
        self._step(run, "backup", "fail", error=reason)
        retry = self.backup_retries.failed(
            run.deploy_id,
            reason,
            self.clock.now(),
            first_minutes=self.s.backup_retry_minutes,
            max_minutes=self.s.backup_retry_max_minutes,
        )
        self._notice(
            run,
            "failed",
            f"{reason}. Updates wait until {retry.next_at:%Y-%m-%d %H:%M} UTC before they try"
            " another backup (Deploy now does not wait)",
        )
        return Done(self._record(run, "aborted", reason))

    def _downgrade(self, run: _Run, release: ReleasePointer) -> str | None:
        """A deploy only moves forward (review finding 6): never to a commit
        older than the one running, never to a release that lacks a
        migration the stores already hold, never onto a migration number
        another file took."""
        old = run.old
        if old is None or old.sha == DEVCHECKOUT_SHA or old.sha == release.sha:
            return None
        behind = self.mirror.is_ancestor(release.sha, old.sha)
        if behind:
            return (
                f"{release.sha[:7]} is older than the running {old.sha[:7]}; "
                "use stonks-deploy rollback to go back"
            )
        lacking = old.migrations.all() - release.migrations.all()
        if lacking:
            return (
                f"{release.sha[:7]} lacks migrations the stores hold "
                f"({', '.join(sorted(lacking))}): a schema downgrade is refused"
            )
        clash = release.migrations.conflicts(old.migrations)
        if clash:
            return f"migration numbers clash: {', '.join(clash)}"
        return None

    def _down_app_refusal(self, launcher: LauncherStatus | None, *, backup: bool) -> Blocker | None:
        """An app that does not answer (finding 4). A deploy goes on only
        when its launcher waits behind ``stop`` (failed-down: a backup was
        taken by the deploy that failed) or is crash-looping (``backoff``):
        both need a fix forward. A launcher still starting the app, or an
        app the owner stopped (exit code 0), is left alone."""
        if self.swapper.stopped():
            return None
        if launcher is None:
            return Blocker(
                kind="app_unavailable",
                label="The app is down and its launcher never reported; start it first.",
                since=self.clock.now(),
            )
        if launcher.phase in ("waiting_stop", "backoff"):
            return None
        if launcher.phase == "exited" and launcher.last_exit_code == 0:
            return Blocker(
                kind="app_unavailable",
                label="The app was stopped on purpose; deploys wait until it runs again.",
                since=self.clock.now(),
            )
        if not backup:
            return None
        return Blocker(
            kind="app_unavailable",
            label=f"The app is down ({launcher.phase}); deploys wait until it serves.",
            since=self.clock.now(),
        )

    def _resume_report(self) -> ResumeReport | None:
        report = None
        for _ in range(30):
            try:
                report = self.app.resume_report()
            except (AppUnavailable, AppRefused):
                report = None
            if report is None or report.complete:
                return report
            self.clock.sleep(2)
        return report

    def _after_swap(self, run: _Run, release: ReleasePointer, switch: _Switch) -> Done:
        self._phase("gate", run)
        self._step(run, "gate")
        gate = self.gate.run(
            release, run.old if run.kind != "restart" else release, baseline_starts=switch.baseline
        )
        if gate.ok:
            self._step(run, "gate", "end")
            return self._passed(run, release, gate)
        self._step(
            run, "gate", "fail", reason=gate.reason, migrations_applied=gate.migrations_applied
        )
        return self._gate_failed(run, release, gate)

    def _passed(self, run: _Run, release: ReleasePointer, gate: GateResult) -> Done:
        self.swapper.pointers.set_current(release.model_copy(update={"await_release": None}))
        self._step(run, "release")
        # Without word the app resumes by itself after 5 minutes (CD-62).
        with contextlib.suppress(AppUnavailable, AppRefused):
            self.app.drain_release(run.deploy_id)
        report = self._resume_report()
        downtime = (
            (gate.healthy_at - run.exit_at).total_seconds()
            if gate.healthy_at and run.exit_at
            else None
        )
        self._step(run, "release", "end")
        result = {"deploy": "deployed", "restart": "deployed", "rollback": "rolled_back"}[run.kind]
        if run.kind == "deploy":
            self._notice(run, "done", resume=report)
        elif run.kind == "rollback":
            self._notice(
                run, "rolled_back", run.actor and f"rolled back by {run.actor}", resume=report
            )
        reason = None if run.kind == "deploy" else f"{run.kind} by {run.actor or 'the deployer'}"
        record = self._record(
            run,
            result,
            reason,
            downtime_s=downtime,
            migrations_applied=bool(new_migrations(release, run.old))
            if run.kind == "deploy"
            else False,
        )
        notes: list[str] = []
        self_update = False
        if run.kind == "deploy":
            keep = {release.sha}
            if run.old is not None:
                keep.add(run.old.sha)
            mine = self.selfupdate.current()
            if mine is not None:
                keep.add(mine.sha)
                if mine.previous is not None:
                    # The supervisor's fallback deployer (finding 17).
                    keep.add(mine.previous.sha)
            running = self.selfupdate.running()
            if running is not None:
                keep.add(running.sha)  # the copy this process runs from
            self.builder.prune(keep, self.s.keep_releases)
            paths = (
                self.mirror.changed_paths(run.old.sha, release.sha)
                if run.old is not None and run.old.sha != DEVCHECKOUT_SHA
                else None
            )
            if installer_changed(paths):
                self.selfupdate.mark_installer_waiting(release.sha)
                notes.append("installer update waiting: run deploy/pc/install.ps1 once")
            self_update = self.selfupdate.update_to(
                release, self.mirror, running.sha if running is not None else None
            )
            last = self.selfupdate.status().last
            if (
                not self_update
                and last is not None
                and last.to_sha == release.sha
                and last.result in ("failed", "skipped")
            ):
                notes.append(last.reason or last.result)
        return Done(record, self_update, notes)

    def _gate_failed(self, run: _Run, release: ReleasePointer, gate: GateResult) -> Done:
        reason = gate.reason or "the health gate failed"
        if gate.migrations_applied:
            self._phase("failed_down", run)
            self._step(run, "failed_down", reason=reason)
            kept = self.rollback.fail_down(reason, run.deploy_id)
            if kept.kept:
                # It migrated the stores and still serves: it stays up, an
                # older release could not run on them anyway (finding 9).
                with contextlib.suppress(AppUnavailable, AppRefused):
                    self.app.drain_release(run.deploy_id)
                text = f"{reason}. It changed the database and still serves, so it keeps running."
                self._notice(run, "failed", text, extra="Fix forward: merge a fix.", critical=True)
                return Done(self._record(run, "failed_down", text, migrations_applied=True))
            extra = (
                f"Backup {run.backup_id} was taken before the update. "
                "Fix forward: merge a fix, it installs by itself. "
                f"Or on the PC: stonks-deploy rollback --restore {run.backup_id or '<backup-id>'}"
            )
            self._notice(run, "failed_down", reason, extra=extra, critical=True)
            return Done(self._record(run, "failed_down", reason, migrations_applied=True))
        previous = run.old if run.kind != "restart" else None
        if previous is not None and previous.sha == DEVCHECKOUT_SHA:
            # Only a cutover comes from the dev checkout: it is the way back
            # until the first release passed this gate, and never after (CD-36).
            if self.swapper.runner.has_original():
                return self._back_to_checkout(run, reason)
            previous = None
        if previous is None or previous.sha == release.sha:
            self._step(run, "failed_down", reason=reason)
            self._notice(
                run, "failed", f"{reason}; there is no other release to go back to", critical=True
            )
            return Done(self._record(run, "failed_down", f"{reason}; no release to roll back to"))
        self._phase("rolling_back", run)
        self._step(run, "rollback", previous=previous.model_dump(mode="json"))
        rolled = self.rollback.to_previous(release, previous, run.deploy_id)
        if rolled.ok:
            self.swapper.pointers.set_current(previous.model_copy(update={"await_release": None}))
            with contextlib.suppress(AppUnavailable, AppRefused):
                self.app.drain_release(run.deploy_id)
            self._step(run, "rollback", "end", already_serving=rolled.already_serving)
            extra = (
                f"{previous.sha[:7]} kept serving; it was not restarted."
                if rolled.already_serving
                else f"It runs {previous.sha[:7]} again."
            )
            self._notice(run, "rolled_back", reason, extra=extra)
            return Done(self._record(run, "rolled_back", reason))
        self._step(run, "rollback", "fail", reason=rolled.reason)
        text = f"{reason}. The previous version did not start either: {rolled.reason}"
        wait = self._retry_wait(0)
        self.retries.save(
            RollbackRetry(
                deploy_id=run.deploy_id,
                failed=release,
                previous=previous,
                ref=run.ref,
                reason=reason,
                next_at=self.clock.now() + wait,
            )
        )
        minutes = round(wait.total_seconds() / 60)
        extra = f"The deployer tries the previous version again in {minutes} minutes."
        self._notice(run, "failed", text, extra=extra, critical=True)
        return Done(self._record(run, "failed_down", text))

    def _back_to_checkout(self, run: _Run, reason: str) -> Done:
        """The first release failed: the dev checkout's own task runs again
        and the cutover can be tried again."""
        self._phase("rolling_back", run)
        self._step(run, "rollback", previous=DEVCHECKOUT_SHA)
        back = self.rollback.to_checkout(run.deploy_id)
        if not back.ok:
            self._step(run, "rollback", "fail", reason=back.reason)
            text = f"{reason}. The dev checkout did not start again either: {back.reason}"
            extra = "On the PC: deploy\\pc\\uninstall.ps1 -RestoreAppTask, then start the task."
            self._notice(run, "failed", text, extra=extra, critical=True)
            return Done(self._record(run, "failed_down", text))
        self._step(run, "rollback", "end")
        text = f"{reason}; the dev checkout runs again"
        self._notice(run, "rolled_back", reason, extra="The dev checkout runs again.")
        return Done(self._record(run, "rolled_back", text))

    def _retry_wait(self, attempts: int) -> timedelta:
        return retry_wait(
            attempts,
            first_minutes=self.s.rollback_retry_minutes,
            max_minutes=self.s.rollback_retry_max_minutes,
        )

    def retry_rollback(self) -> Done | None:
        """Try the previous release again when its wait is over, or at once
        when the launcher brought it up by itself. ``None``: nothing to try,
        not yet, or it failed again and the next wait is longer. Never while
        ``stop`` holds the app down, and given up once another release is
        current (a fix was installed)."""
        retry = self.retries.get()
        if retry is None:
            return None
        current = self.swapper.pointers.current()
        if current is None or current.sha not in (retry.previous.sha, retry.failed.sha):
            self.retries.clear()
            return None
        if self.swapper.stopped():
            return None
        if self.clock.now() < retry.next_at and not self.rollback.serves(retry.previous):
            return None
        tries = retry.attempts + 1
        previous = retry.previous
        run = self._new_run(
            "rollback",
            CommitRef(sha=previous.sha, pr=previous.pr, title=previous.title),
            "auto",
            None,
        )
        run.deploy_id = f"{retry.deploy_id}-retry{tries}"
        run.old = retry.failed

        def body() -> Outcome:
            self._phase("rolling_back", run)
            result = self.rollback.again(retry.failed, previous, retry.deploy_id)
            if not result.ok:
                retry.attempts = tries
                retry.next_at = self.clock.now() + self._retry_wait(tries)
                self.retries.save(retry)
                self._phase("failed_down", None)
                return Deferred([], result.reason or "the previous version failed again")
            self.swapper.pointers.set_current(previous.model_copy(update={"await_release": None}))
            with contextlib.suppress(AppUnavailable, AppRefused):
                self.app.drain_release(retry.deploy_id)
            self.notifier.send(
                DeployNotice(
                    deploy_id=run.deploy_id,
                    kind="rolled_back",
                    sha=retry.ref.sha,
                    pr=retry.ref.pr,
                    title=retry.ref.title,
                    reason=retry.reason,
                    text=notice_text(
                        "rolled_back",
                        retry.ref,
                        retry.reason,
                        extra=f"It runs {previous.sha[:7]} again (try {tries}).",
                    ),
                )
            )
            return Done(self._record(run, "rolled_back", f"{retry.reason}; try {tries} worked"))

        outcome = self._locked(run, body)
        return outcome if isinstance(outcome, Done) else None

    # ---- the cutover from the dev checkout (section 10) ------------------------------

    def cutover(self, sha: str, actor: str, reason: str) -> Outcome:
        """Install the first release while the app is stopped: the dev
        checkout ran a version without the drain, so the owner stopped it
        by hand after pausing the backfill. Build, rehearse, an offline
        backup, switch, start, gate. Refused while the app answers. Until
        the gate passes the dev checkout is the way back (CD-36)."""
        if self.app.health() or not self.swapper.port_free():
            label = "The app still runs; pause the backfill and stop it first (docs/deploy.md)."
            return Deferred([Blocker(kind="app_unavailable", label=label, hard=True)], label, sha)
        current = self.swapper.pointers.current()
        if current is not None and current.sha != DEVCHECKOUT_SHA:
            label = f"Already cut over: {current.sha[:7]} runs from a release."
            return Deferred([Blocker(kind="config", label=label, hard=True)], label, sha)
        try:
            details = self.mirror.details(sha)
            ref = CommitRef(sha=sha, pr=details.pr, title=details.title)
        except BuildFailed:
            ref = CommitRef(sha=sha)
        run = self._new_run("deploy", ref, "manual", actor)
        run.old = None

        def body() -> Outcome:
            blockers = resource_blockers(
                self.probe,
                disk_path=self.home,
                min_memory_gb=self.s.min_free_memory_gb,
                min_disk_gb=self.s.min_free_disk_gb,
                now=self.clock.now(),
            )
            if blockers:
                return Deferred(blockers, blockers[0].label, sha)
            self._step(run, "plan", sha=sha, kind="deploy", trigger="manual", actor=actor)
            self._phase("building", run)
            self._step(run, "build")
            try:
                info = self.builder.build(sha)
            except (BuildFailed, HeavyLockTimeout, OSError) as exc:
                self._step(run, "build", "fail", error=str(exc)[:300])
                return Done(self._record(run, "aborted", f"build failed: {exc}"))
            release = self.builder.pointer(info)
            self._step(run, "build", "end", release=release.model_dump(mode="json"))
            self._phase("rehearsing", run)
            self._step(run, "rehearse")
            rehearsed = self.rehearsal.run(Path(release.path), sha)
            if not rehearsed.ok:
                self._step(run, "rehearse", "fail", error=rehearsed.reason)
                return Done(self._record(run, "aborted", f"rehearsal failed: {rehearsed.reason}"))
            self._step(run, "rehearse", "end")
            self._phase("backing_up", run)
            self._step(run, "backup")
            stored = self.stored_migrations(Path(release.path))
            scope = backup_scope(release.migrations, stored)
            try:
                if scope == "full":
                    backup_id = self.offline_backup(Path(release.path))
                elif scope == "state":
                    backup_id = self._take_snapshot(run)
                else:
                    backup_id = None
            except (BackupFailed, SnapshotFailed) as exc:
                self._step(run, "backup", "fail", error=str(exc))
                return Done(self._record(run, "aborted", str(exc)))
            run.backup_id = backup_id
            self._step(run, "backup", "end", backup_id=backup_id)
            self._phase("swapping", run)
            self.swapper.hold_on()
            new = release.model_copy(
                update={"since": self.clock.now(), "await_release": run.deploy_id}
            )
            # What the stores held before, so the gate knows whether this
            # release changed them. Unreadable stores count as changed.
            run.old = ReleasePointer(
                sha=DEVCHECKOUT_SHA, path="", migrations=stored or Migrations()
            )
            launcher = self.swapper.launcher()  # left by an earlier try
            baseline = launcher.start_count if launcher else None
            self._step(
                run,
                "swap",
                "start",
                intent=new.model_dump(mode="json"),
                old=run.old.model_dump(mode="json"),
            )
            self.swapper.pointers.switch(new, None)
            write_app_env(self.home, self.s)
            self.swapper.stop_off()
            exit_at = self.clock.now()
            self._step(
                run,
                "swap",
                "end",
                release=new.model_dump(mode="json"),
                backup_id=backup_id,
                exit_at=exit_at.isoformat(),
                baseline=baseline,
            )
            self.swapper.hold_off()
            self.swapper.start_if_needed()
            run.exit_at = exit_at
            return self._after_swap(run, release, _Switch(backup_id, exit_at, baseline))

        return self._locked(run, body)

    def _take_snapshot(self, run: _Run) -> str:
        """The state snapshot (``state-<deploy id>``) while the app is stopped."""
        root = self.home / "snapshots"
        snap = take_state_snapshot(
            self.s.data_dir / "state.sqlite", root, run.deploy_id, self.clock.now()
        )
        # A snapshot from before an upgrade stays until the new version
        # passed a full trading day (REQ-OPS-DEP-16).
        held = {h.backup_id for h in held_backups(self.home)}
        prune_snapshots(root, keep=max(2, self.s.keep_releases), protect={snap.id} | held)
        return snap.id

    def stored_migrations(self, release: Path) -> Migrations | None:
        """The migrations the stopped stores record, read only with the
        release's own Python (it has DuckDB). None when they cannot be read."""
        import json

        from stonks.autodeploy.rehearsal import venv_exe

        script = (
            "import json,sqlite3,sys,duckdb;"
            "s=sqlite3.connect('file:'+sys.argv[1]+'?mode=ro',uri=True);"
            "st=[r[0] for r in s.execute('SELECT version FROM schema_migrations')];"
            "l=duckdb.connect(sys.argv[2],read_only=True);"
            "lk=[r[0] for r in l.execute('SELECT version FROM schema_migrations').fetchall()];"
            "print(json.dumps({'state':st,'lake':lk}))"
        )
        data = self.s.data_dir
        result = self.builder.shell.run(
            [
                str(venv_exe(release, "python")),
                "-c",
                script,
                (data / "state.sqlite").as_posix(),
                str(data / "lake.duckdb"),
            ],
            cwd=release,
            timeout=300,
        )
        if not result.ok:
            return None
        try:
            found = json.loads(result.stdout.strip().splitlines()[-1])
            return Migrations(
                state=[str(v) for v in found["state"]], lake=[str(v) for v in found["lake"]]
            )
        except (ValueError, KeyError, TypeError, IndexError):
            return None

    def _cli_env(self) -> dict[str, str]:
        """The app's environment, for a release's own ``stonks`` CLI."""
        from stonks.autodeploy.settings import read_env_file

        return {
            **os.environ,
            **read_env_file(self.s.env_file),
            **self.s.app_env,
            "STONKS_DATA_DIR": str(self.s.data_dir),
        }

    def _disk_verifier(self) -> Verify:
        """The running release's own ``stonks backup verify``, for an app that
        cannot verify a large backup within one request (CD-18). Built only
        when it is needed."""

        def verify(backup_id: str, keep_drained: Callable[[], None]) -> None:
            from stonks.autodeploy.rehearsal import venv_exe

            current = self.swapper.pointers.current()
            if current is None:
                raise BackupFailed(f"no current release to check backup {backup_id} with")
            release = Path(current.path)
            try:
                env = self._cli_env()
            except OSError as exc:
                raise BackupFailed(f"the env file cannot be read: {exc}") from None
            DiskVerifier(
                self.builder.shell,
                self.clock,
                stonks=venv_exe(release, "stonks"),
                cwd=release,
                env=env,
                log=self.home / "logs" / "backup-verify.log",
                timeout_s=self.s.backup_verify_timeout_seconds,
            )(backup_id, keep_drained)

        return verify

    def offline_backup(self, release: Path) -> str:
        """``stonks backup backup`` then ``verify`` with the release's own CLI,
        while the app is stopped (it holds the lake when it runs)."""
        import re

        from stonks.autodeploy.rehearsal import venv_exe

        env = self._cli_env()
        stonks = str(venv_exe(release, "stonks"))
        shell = self.builder.shell
        made = shell.run(
            # No pruning here: deleting an old backup takes long, and the
            # app is down. The nightly backup does it.
            [stonks, "backup", "backup", "--no-prune"],
            cwd=release,
            env=env,
            timeout=self.s.backup_timeout_seconds,
        )
        found = re.search(r"^backup (\S+) written", made.stdout, re.MULTILINE)
        if not made.ok or found is None:
            raise BackupFailed(f"the backup failed: {(made.stderr or made.stdout).strip()[-300:]}")
        backup_id = found.group(1)
        checked = shell.run(
            [stonks, "backup", "verify", backup_id],
            cwd=release,
            env=env,
            timeout=self.s.backup_timeout_seconds,
        )
        if not checked.ok:
            text = (checked.stderr or checked.stdout).strip()[-300:]
            raise BackupFailed(f"backup {backup_id} failed verification: {text}")
        return backup_id

    # ---- restart and manual rollback ------------------------------------------------

    def restart(self, actor: str, reason: str) -> Outcome:
        """Drain, exit, start the same release, gate it, resume (CD-55)."""
        current = self.swapper.pointers.current()
        if current is None:
            return Deferred(
                [Blocker(kind="config", label="No release is recorded yet.")], "no current release"
            )
        run = self._new_run(
            "restart",
            CommitRef(sha=current.sha, pr=current.pr, title=current.title),
            "manual",
            actor,
        )

        def body() -> Outcome:
            self._step(
                run,
                "plan",
                kind="restart",
                sha=current.sha,
                actor=actor,
                reason=reason,
                old=current.model_dump(mode="json"),
            )
            switched = self._drain_and_switch(
                run, current, origin="cli", backup="none", manual=True, long_jobs=None
            )
            if isinstance(switched, (Deferred, Done)):
                return switched
            return self._after_swap(run, current, switched)

        return self._locked(run, body)

    def manual_rollback(self, actor: str, reason: str) -> Outcome:
        """Back to ``previous.json`` when no migration was applied since it
        (CD-27); otherwise refused with the restore command."""
        current = self.swapper.pointers.current()
        previous = self.swapper.pointers.previous()
        if (
            current is None
            or previous is None
            or previous.sha == current.sha
            or previous.sha == DEVCHECKOUT_SHA
        ):
            return Deferred(
                [Blocker(kind="config", label="There is no previous release to roll back to.")],
                "no previous release",
            )
        clash = previous.migrations.conflicts(current.migrations)
        if clash:
            label = f"The previous release names other migrations: {', '.join(clash)}."
            return Deferred([Blocker(kind="config", label=label, hard=True)], label)
        if new_migrations(current, previous):
            label = (
                "The running version changed the database since the previous one, so a rollback "
                "needs a restore on the PC: stonks-deploy rollback --restore <backup-id>."
            )
            return Deferred([Blocker(kind="config", label=label, hard=True)], label)
        if left_by_rollback(current, previous, self.history.recent()):
            label = left_by_rollback_reason(previous)
            return Deferred([Blocker(kind="config", label=label, hard=True)], label)
        run = self._new_run(
            "rollback",
            CommitRef(sha=previous.sha, pr=previous.pr, title=previous.title),
            "manual",
            actor,
        )

        def body() -> Outcome:
            self._step(
                run,
                "plan",
                kind="rollback",
                sha=previous.sha,
                actor=actor,
                reason=reason,
                old=current.model_dump(mode="json"),
            )
            if self.rollback.serves(previous):
                # The app already serves the previous release: only the
                # pointers go back, nothing is drained or restarted.
                self._step(run, "rollback", previous=previous.model_dump(mode="json"))
                self.swapper.pointers.switch(
                    previous.model_copy(update={"since": self.clock.now(), "await_release": None}),
                    current,
                )
                self._step(run, "rollback", "end", already_serving=True)
                self._notice(
                    run,
                    "rolled_back",
                    f"rolled back by {actor}",
                    extra=f"{previous.sha[:7]} kept serving; it was not restarted.",
                )
                return Done(
                    self._record(
                        run,
                        "rolled_back",
                        f"rollback by {actor}; {previous.sha[:7]} already served",
                    )
                )
            switched = self._drain_and_switch(
                run, previous, origin="console", backup="none", manual=True, long_jobs=None
            )
            if isinstance(switched, (Deferred, Done)):
                return switched
            return self._after_swap(run, previous, switched)

        return self._locked(run, body)

    # ---- recovery from the journal (CD-34) -------------------------------------------

    def recover(self) -> Done | None:
        open_run = self.journal.open_deploy()
        if open_run is None:
            return None
        data = open_run.data
        old = ReleasePointer.model_validate(data["old"]) if data.get("old") else None
        sha = str(data.get("sha") or "unknown")
        kind: RunKind = data.get("kind", "deploy")
        run = _Run(
            kind=kind,
            deploy_id=open_run.deploy_id,
            started=open_run.entries[0].at,
            ref=CommitRef(sha=sha),
            trigger=data.get("trigger", "auto"),
            actor=data.get("actor"),
            old=old,
            merged_at=datetime.fromisoformat(data["merged_at"]) if data.get("merged_at") else None,
            backup_id=data.get("backup_id"),
        )
        if data.get("exit_at"):
            run.exit_at = datetime.fromisoformat(data["exit_at"])
        try:
            self.lock.acquire(run.deploy_id, self.clock.now(), resume_id=run.deploy_id)
        except LockBusy:
            return None
        try:
            release = (
                ReleasePointer.model_validate(data["release"]) if data.get("release") else None
            )
            current = self.swapper.pointers.current()
            if release is None and data.get("intent"):
                # Stopped between the switch intent and its end line
                # (finding 12): the pointer tells whether it moved.
                intent = ReleasePointer.model_validate(data["intent"])
                if current is not None and current.sha == intent.sha:
                    release = intent
            switched = (
                (open_run.ended("swap") or release is not None)
                and release is not None
                and current is not None
                and current.sha == release.sha
            )
            if not switched:
                # Nothing was switched: lift any drain, let the old app run.
                self.swapper.undrain("the deployer restarted before the swap")
                self.swapper.hold_off()
                self.swapper.start_if_needed()
                step = open_run.last.step
                reason = f"the deployer stopped during step '{step}'; the running version was not changed"
                return Done(self._record(run, "aborted", reason))
            assert release is not None
            self.swapper.hold_off()
            self.swapper.start_if_needed()
            if open_run.ended("gate"):
                return self._passed(run, release, GateResult(True))
            if open_run.reached("rollback") or open_run.reached("failed_down"):
                gate = GateResult(
                    False,
                    "the deployer restarted during a rollback",
                    migrations_applied=bool(data.get("migrations_applied")),
                )
                return self._gate_failed(run, release, gate)
            launcher = self.swapper.launcher()
            baseline = data.get("baseline")
            # A restart keeps its release, so there the launcher may still
            # show the exit of the old process.
            new_one = kind != "restart" or baseline is None
            if new_one and launcher and launcher.sha == release.sha:
                baseline = launcher.start_count - 1
            return self._after_swap(
                run, release, _Switch(run.backup_id, run.exit_at or self.clock.now(), baseline)
            )
        finally:
            self.lock.release()


def deferral_key(outcome: Deferred) -> str:
    kinds = ",".join(sorted({b.kind for b in outcome.blockers}))
    return f"{outcome.sha or 'none'}:{kinds}"


def hours(value: float) -> timedelta:
    return timedelta(hours=value)
