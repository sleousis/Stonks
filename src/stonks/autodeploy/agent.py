"""The deployer's main loop (docs/design/auto-deploy.md sections 6 and 8).

Every pass: run the inbox commands, deliver queued notices, poll ``main``,
wait for the quiet period and the checks, and deploy the newest green
commit when nothing blocks it. ``state.json`` is written after every pass,
so the Deploys view works while the deployer is busy or down.
"""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from stonks.autodeploy.app_client import AppClient
from stonks.autodeploy.audit import AuditOutbox
from stonks.autodeploy.contract import (
    DEPLOY_TOKEN_ENV,
    SELF_UPDATE_EXIT_CODE,
    STATE_FILE,
    Blocker,
    CommitRef,
    ControlCommand,
    ControlOutcome,
    DeployerInfo,
    DeployNotice,
    DeployPhase,
    DeployState,
    HistoryRecord,
    RunningRelease,
)
from stonks.autodeploy.control import DeployLock, Inbox, InstanceLock, LockBusy, PauseSwitch
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.gate import HealthGate
from stonks.autodeploy.github import ChecksClient, GitHubBusy, RemoteHead
from stonks.autodeploy.history import History
from stonks.autodeploy.http import Http, HttpUnavailable, UrllibHttp
from stonks.autodeploy.journal import Journal
from stonks.autodeploy.notices import Notifier, notice_text
from stonks.autodeploy.pipeline import (
    Deferred,
    DeployRequest,
    Done,
    Outcome,
    Pipeline,
    deferral_key,
    write_app_env,
)
from stonks.autodeploy.planner import (
    ChecksVerdict,
    WatchState,
    is_runtime_change,
    judge_checks,
    newest_green,
    observe_head,
    quiet_over,
)
from stonks.autodeploy.rehearsal import Rehearsal
from stonks.autodeploy.release import BuildFailed, Mirror, ReleaseBuilder
from stonks.autodeploy.rollback import Rollback
from stonks.autodeploy.runner import AppRunner, build_runner
from stonks.autodeploy.selfupdate import SelfUpdate
from stonks.autodeploy.settings import DeploySettings, read_env_file
from stonks.autodeploy.swap import Swapper
from stonks.autodeploy.system import Machine
from stonks.autodeploy.watchdog import (
    DEPLOY_LIMIT_S,
    IDLE_LIMIT_S,
    Watchdog,
    WatchedClock,
    WatchedHttp,
    WatchedShell,
)

WATCH_FILE = "watch.json"
MIRROR_DIR = "mirror.git"


@dataclass
class Parts:
    """Every collaborator, built once; tests build their own with fakes."""

    home: Path
    settings: DeploySettings
    machine: Machine
    http: Http
    remote: RemoteHead
    checks: ChecksClient
    mirror: Mirror
    app: AppClient
    runner: AppRunner
    swapper: Swapper
    notifier: Notifier
    history: History
    journal: Journal
    lock: DeployLock
    pause: PauseSwitch
    inbox: Inbox
    selfupdate: SelfUpdate
    pipeline: Pipeline
    watchdog: Watchdog = field(default_factory=Watchdog)


#: Phases in which no deploy step runs.
_BETWEEN_DEPLOYS = frozenset({"idle", "waiting_checks", "quiet", "deferred", "failed_down"})


def _env(settings: DeploySettings) -> dict[str, str]:
    try:
        return read_env_file(settings.env_file)
    except OSError:
        return {}


def build_parts(
    home: Path,
    settings: DeploySettings,
    *,
    machine: Machine | None = None,
    http: Http | None = None,
    runner: AppRunner | None = None,
) -> Parts:
    watchdog = Watchdog()
    machine = machine or Machine()
    machine = Machine(
        clock=WatchedClock(machine.clock, watchdog),
        shell=WatchedShell(machine.shell, watchdog),
        probe=machine.probe,
    )
    http = WatchedHttp(http or UrllibHttp(), watchdog)
    env = _env(settings)
    clock, shell, probe = machine.clock, machine.shell, machine.probe
    app = AppClient(http, settings.app_url, env.get(DEPLOY_TOKEN_ENV), settings.app_timeout_seconds)
    runner = runner or build_runner(settings, shell, home)
    mirror = Mirror(shell, home / MIRROR_DIR, settings.repo_url, settings.branch)
    swapper = Swapper(
        home=home,
        app=app,
        runner=runner,
        probe=probe,
        clock=clock,
        host=settings.host,
        port=settings.port,
        deadline_s=settings.drain_deadline_seconds,
        expiry_s=settings.drain_expiry_seconds,
        exit_wait_s=settings.exit_wait_seconds,
    )
    gate = HealthGate(
        app=app,
        clock=clock,
        launcher=swapper.launcher,
        db_init_timeout_s=settings.db_init_timeout_seconds,
        health_timeout_s=settings.health_timeout_seconds,
        stable_s=settings.gate_stable_seconds,
    )
    notifier = Notifier(home=home, app=app, http=http, env=lambda: _env(settings), now=clock.now)
    history = History(home)
    journal = Journal(home)
    lock = DeployLock(home, probe, timedelta(hours=settings.deploy_lock_stale_hours))
    selfupdate = SelfUpdate(home, shell, now=clock.now)
    pipeline = Pipeline(
        home=home,
        settings=settings,
        clock=clock,
        probe=probe,
        mirror=mirror,
        builder=ReleaseBuilder(
            home=home,
            mirror=mirror,
            shell=shell,
            clock=clock,
            heavy_lock_path=settings.heavy_lock,
            heavy_lock_stale_minutes=settings.heavy_lock_stale_minutes,
        ),
        rehearsal=Rehearsal(
            shell=shell,
            clock=clock,
            http=http,
            home=home,
            backups=settings.backups_root(),
            port=settings.rehearsal_port,
            timeout_seconds=settings.rehearsal_timeout_seconds,
        ),
        app=app,
        swapper=swapper,
        gate=gate,
        rollback=Rollback(swapper=swapper, gate=gate),
        notifier=notifier,
        history=history,
        journal=journal,
        lock=lock,
        selfupdate=selfupdate,
    )
    return Parts(
        home=home,
        settings=settings,
        machine=machine,
        http=http,
        remote=RemoteHead(shell, settings.repo_url, settings.branch),
        checks=ChecksClient(
            http=http,
            clock=clock,
            repo=settings.github_repo,
            api=settings.github_api,
            token=env.get(settings.github_token_env) or None,
        ),
        mirror=mirror,
        app=app,
        runner=runner,
        swapper=swapper,
        notifier=notifier,
        history=history,
        journal=journal,
        lock=lock,
        pause=PauseSwitch(home),
        inbox=Inbox(home),
        selfupdate=selfupdate,
        pipeline=pipeline,
        watchdog=watchdog,
    )


def _verdict(record: HistoryRecord) -> tuple[ControlOutcome, str]:
    ok = record.result in ("deployed", "rolled_back")
    return "done" if ok else "failed", f"{record.result}: {record.reason or ''}".strip(": ")


class Agent:
    def __init__(self, parts: Parts) -> None:
        self.p = parts
        self.s = parts.settings
        self.clock = parts.machine.clock
        self.watch = read_model(parts.home / WATCH_FILE, WatchState) or WatchState()
        self.phase: DeployPhase = "idle"
        self.deploy_id: str | None = None
        self.target: CommitRef | None = None
        self.blockers: list[Blocker] = []
        self.checks_state: dict[str, str] = {}
        self.github_problem: str | None = None
        self.force_jobs = False
        self.manual_actor: str | None = None
        self.retry_build_at: datetime | None = None
        #: Aborted deploys in a row: the retry wait doubles (finding 16).
        self.aborted_in_row = 0
        #: A drain that was put off is tried again only after this (finding
        #: 2): the app is not drained and undrained every poll.
        self.retry_drain_at: datetime | None = None
        self.drains_in_row = 0
        self.down_since: datetime | None = None
        self.last_roster: datetime | None = None
        self.exit_code: int | None = None
        #: The deployer build this process runs and when it started (CD-63).
        self.build = parts.selfupdate.running()
        self.started_at = self.clock.now()
        self._lag: tuple[tuple[str | None, str | None, str | None], str | None] | None = None
        parts.pipeline._on_phase = self._on_phase

    # ---- state.json -------------------------------------------------------------------

    def _on_phase(
        self, phase: DeployPhase, deploy_id: str | None, target: CommitRef | None
    ) -> None:
        self.phase = phase
        self.deploy_id = deploy_id
        if target is not None:
            self.target = target
        self.write_state()

    def write_state(self) -> None:
        idle = self.phase in _BETWEEN_DEPLOYS
        self.p.watchdog.limit_s = IDLE_LIMIT_S if idle else DEPLOY_LIMIT_S
        self.p.watchdog.beat()
        current = self.p.swapper.pointers.current()
        running = (
            RunningRelease(sha=current.sha, since=current.since, pr=current.pr, title=current.title)
            if current
            else None
        )
        state = DeployState(
            phase=self.phase,
            deploy_id=self.deploy_id,
            target=self.target,
            running=running,
            blockers=self.blockers,
            paused=self.p.pause.get(),
            waiting=[CommitRef(sha=sha) for sha in self.watch.pending],
            checks=self.checks_state,
            installer_update_waiting=self.p.selfupdate.installer_waiting(),
            github_problem=self.github_problem,
            updated_at=self.clock.now(),
            deployer=self._deployer_info(current.sha if current else None),
        )
        write_json(self.p.home / STATE_FILE, state)

    def _deployer_info(self, app_sha: str | None) -> DeployerInfo:
        """Which deployer build runs, its last self-update and a warning
        while it lags the app's deployer code (REQ-OPS-CD-35, CD-63)."""
        update = self.p.selfupdate
        mine = self.build.sha if self.build else None
        pointer = update.current()
        status = update.status()
        last = status.last
        key = (mine, app_sha, last.at.isoformat() if last else None)
        if self._lag is None or self._lag[0] != key:
            try:
                warning = update.lag_warning(mine, app_sha, self.p.mirror)
            except Exception as exc:  # a broken mirror never stops the state file
                warning = f"Could not compare the deployer with the app: {exc}"
            self._lag = (key, warning)
        return DeployerInfo(
            sha=mine,
            pid=os.getpid(),
            started_at=self.started_at,
            pointer_sha=pointer.sha if pointer and pointer.sha != mine else None,
            last_update=last,
            last_updated_at=status.last_updated_at,
            warning=self._lag[1],
        )

    def _catch_up(self) -> None:
        """Between deploys, move onto the running release's deployer when a
        hand-over was missed (REQ-OPS-CD-63)."""
        current = self.p.swapper.pointers.current()
        mine = self.build.sha if self.build else None
        try:
            moved = self.p.selfupdate.catch_up(current, self.p.mirror, mine)
        except Exception as exc:
            if current is not None:
                self.p.selfupdate.record_outcome(
                    mine, current.sha, "failed", f"{type(exc).__name__}: {exc}"
                )
            return
        if moved:
            self.exit_code = SELF_UPDATE_EXIT_CODE
        else:
            self._alert_failed_check()

    def _alert_failed_check(self) -> None:
        """A new deployer that failed its self-check never took over: admins
        hear it once per version (REQ-OPS-CD-35). The supervisor alerts
        itself when a new deployer passes the check and then crashes."""
        failed = self.p.selfupdate.take_failed_check()
        if failed is None:
            return
        reason = f"{failed.reason}. The current deployer keeps running"
        self.p.notifier.send(
            DeployNotice(
                deploy_id=f"selfcheck-{failed.to_sha[:12]}",
                kind="deployer_fallback",
                sha=failed.to_sha,
                reason=reason,
                text=notice_text("deployer_fallback", None, reason),
                critical=True,
            )
        )

    def _save_watch(self) -> None:
        write_json(self.p.home / WATCH_FILE, self.watch)

    # ---- the loop -------------------------------------------------------------------------

    def run_forever(self) -> int:
        """Until a self-update (exit code 3) or a fatal error."""
        instance = InstanceLock(self.p.home, self.p.machine.probe)
        instance.acquire()
        self.p.watchdog.start()
        try:
            write_app_env(self.p.home, self.s)
            self.recover()
            while self.exit_code is None:
                try:
                    self.tick()
                except Exception as exc:  # one bad pass never ends the loop (finding 18)
                    self.github_problem = f"the deployer hit an error: {type(exc).__name__}: {exc}"
                    with contextlib.suppress(Exception):
                        self.write_state()
                self.clock.sleep(self.s.poll_seconds)
            return self.exit_code
        finally:
            self.p.watchdog.stop()
            instance.release()

    def recover(self) -> None:
        """Finish what a crash, a reboot or an error left open, and answer
        the command that asked for it."""
        done = self.p.pipeline.recover()
        if done is not None:
            self._after(done)
        self._answer_interrupted()

    def _answer_interrupted(self) -> None:
        """A Roll back or Restart that was cut off never runs again (CD-34):
        its outcome is what the recovery made of it."""
        inbox = self.p.inbox
        claimed = inbox.claimed()
        if claimed is None or self.p.journal.open_deploy() is not None:
            return
        command = next((c for c in inbox.pending() if c.id == claimed), None)
        if command is None:  # answered already
            inbox.unclaim()
            return
        ran = next(
            (
                r
                for r in self.p.history.recent()
                if r.kind == command.action
                and r.actor == command.actor
                and r.started_at >= command.at
            ),
            None,
        )
        now = self.clock.now()
        if ran is not None:
            inbox.complete(command, *_verdict(ran), now)
            return
        inbox.complete(
            command,
            "failed",
            "the deployer stopped before it changed anything; send it again if you still want it",
            now,
        )

    def tick(self) -> None:
        now = self.clock.now()
        self.blockers = []
        claimed = self.p.inbox.claimed()
        if claimed is not None:
            self.recover()
            if self.exit_code is not None:
                return
        for command in self.p.inbox.pending():
            if command.id == claimed and self.p.inbox.claimed() == claimed:
                continue  # cut off, and another process still holds the lock
            self.handle(command)
            if self.exit_code is not None:
                return
        self._catch_up()
        if self.exit_code is not None:
            self.write_state()
            return
        self._housekeeping(now)
        self._retry_rollback()
        try:
            self._poll(now)
            self._show_rollback_retry(now)
        finally:
            self._save_watch()
            self.write_state()

    def _retry_rollback(self) -> None:
        """The previous release failed its gate too: try it again with
        backoff, also while automatic updates are paused (CD-21)."""
        done = self.p.pipeline.retry_rollback()
        if done is not None:
            self._after(done)

    def _show_rollback_retry(self, now: datetime) -> None:
        retry = self.p.pipeline.retries.get()
        if retry is None or self.phase != "idle":
            return
        self.phase = "failed_down"
        self.blockers = [
            *self.blockers,
            Blocker(
                kind="app_unavailable",
                label=(
                    f"The previous version {retry.previous.sha[:7]} did not start either;"
                    f" trying again after {retry.next_at:%H:%M} UTC (tries so far:"
                    f" {retry.attempts + 1})."
                ),
                since=now,
            ),
        ]

    def _watch_app(self, now: datetime) -> None:
        """Alert when the app is down outside a deploy (finding 10): after
        10 minutes, and every 2 hours while it stays down. The notifier
        sends Telegram itself while the app cannot."""
        if self.p.swapper.pointers.current() is None or self.p.swapper.stopped():
            self.down_since = None
            return
        if self.p.app.health():
            self.down_since = None
            return
        if self.down_since is None:
            self.down_since = now
            return
        if now - self.down_since < timedelta(minutes=10):
            return
        if not self.p.notifier.due("app-down", timedelta(hours=2)):
            return
        launcher = self.p.swapper.launcher()
        state = f"the launcher reports {launcher.phase}" if launcher else "no launcher status"
        reason = f"down since {self.down_since:%H:%M} UTC, {state}"
        self.p.notifier.send(
            DeployNotice(
                deploy_id=f"app-down-{self.down_since:%Y%m%d%H%M}-{now:%Y%m%d%H}",
                kind="app_down",
                reason=reason,
                text=notice_text("app_down", None, reason),
                critical=True,
            )
        )

    def _housekeeping(self, now: datetime) -> None:
        self.p.notifier.flush_outbox()
        AuditOutbox(self.p.home, self.p.app).flush()
        if self.phase in ("idle", "deferred", "quiet", "waiting_checks", "failed_down"):
            self._watch_app(now)
        roster_due = self.last_roster is None or now - self.last_roster >= timedelta(minutes=10)
        if roster_due and self.p.notifier.refresh_roster():
            self.last_roster = now
        last = self.p.history.recent(1)
        # A reminder every 2 hours until failed-down is resolved (section 11).
        if (
            last
            and last[0].result == "failed_down"
            and self.p.swapper.stopped()
            and now - last[0].ended_at >= timedelta(hours=2)
            and self.p.notifier.due(f"failed-down:{last[0].id}", timedelta(hours=2))
        ):
            record = last[0]
            self.p.notifier.send(
                DeployNotice(
                    deploy_id=f"{record.id}-reminder-{now:%Y%m%d%H}",
                    kind="failed_down",
                    sha=record.sha,
                    reason=record.reason,
                    text=notice_text(
                        "failed_down",
                        CommitRef(sha=record.sha, pr=record.pr, title=record.title),
                        record.reason,
                    ),
                    critical=True,
                )
            )

    def _poll(self, now: datetime) -> None:
        current = self.p.swapper.pointers.current()
        running = current.sha if current else None
        try:
            head = self.p.remote.head()
            self.github_problem = None
        except HttpUnavailable as exc:
            self.github_problem = f"GitHub unreachable since {now:%H:%M}: {exc}"
            self.phase = "idle" if not self.watch.pending else self.phase
            return
        superseded = observe_head(self.watch, head, now, running)
        if superseded or (self.watch.pending and not self.p.mirror.has(head)):
            try:
                self.p.mirror.fetch()
            except BuildFailed as exc:
                self.github_problem = f"fetching main failed: {exc}"
                return
        for sha in superseded:
            self._history_once(sha, "superseded", f"a newer commit {head[:7]} came first", now)
        if not self.watch.pending:
            self.phase, self.target, self.checks_state = "idle", None, {}
            return
        target = self.watch.pending[-1]
        self.target = CommitRef(sha=target)
        if not quiet_over(self.watch, now, self.s.quiet_seconds):
            self.phase = "quiet"
            return
        verdict = self._verdict(target, now)
        if verdict is None:
            return
        self.checks_state = verdict.checks
        if verdict.state == "pending":
            self.phase = "waiting_checks"
            return
        if verdict.state == "failed":
            if target not in self.watch.skipped:
                self.watch.skipped.append(target)
                self.watch.skipped = self.watch.skipped[-50:]
                self._history_once(target, "skipped", verdict.reason, now)
                self._notify_simple(
                    f"skip-{target[:12]}", "skipped", CommitRef(sha=target), verdict.reason
                )
            fallback = self._fallback(running, target, now)
            if fallback is None:
                self.phase = "idle"
                self.blockers = [
                    Blocker(kind="other", label=f"Not installed: {verdict.reason}.", since=now)
                ]
                return
            target = fallback
            self.target = CommitRef(sha=target)
        self._deploy(target, running, now)

    def _verdict(self, sha: str, now: datetime) -> ChecksVerdict | None:
        try:
            runs = self.p.checks.runs(sha)
        except GitHubBusy as exc:
            self.github_problem = str(exc)
            return None
        seen = self.watch.head_seen_at or now
        return judge_checks(
            runs,
            self.s.required_checks,
            waited=now - seen,
            timeout=timedelta(minutes=self.s.checks_timeout_minutes),
        )

    def _fallback(self, running: str | None, failed_head: str, now: datetime) -> str | None:
        """The newest green commit after the running one (CD-5)."""
        try:
            commits = self.p.mirror.between(running, failed_head, limit=10)[1:]
        except BuildFailed:
            return None
        verdicts: list[tuple[str, ChecksVerdict]] = []
        for sha in commits:
            if sha == running:
                break
            verdict = self._verdict_completed(sha)
            if verdict is None:
                return None
            verdicts.append((sha, verdict))
            if verdict.state == "green":
                break
        return newest_green(verdicts)

    def _verdict_completed(self, sha: str) -> ChecksVerdict | None:
        try:
            runs = self.p.checks.runs(sha)
        except GitHubBusy as exc:
            self.github_problem = str(exc)
            return None
        # An older commit's checks are done or will never finish.
        return judge_checks(
            runs, self.s.required_checks, waited=timedelta(days=1), timeout=timedelta(0)
        )

    def _deploy(self, target: str, running: str | None, now: datetime) -> None:
        paused = self.p.pause.get()
        if paused is not None and not self.watch.deploy_now:
            self.phase = "deferred"
            self.blockers = [
                Blocker(
                    kind="paused",
                    label=f"Automatic updates are paused by {paused.by}: '{paused.reason}'.",
                    since=paused.at,
                )
            ]
            return
        if (
            self.retry_build_at is not None
            and now < self.retry_build_at
            and not self.watch.deploy_now
        ):
            self.phase = "deferred"
            self.blockers = [
                Blocker(
                    kind="other",
                    label=f"The last build failed; retrying after {self.retry_build_at:%H:%M}.",
                    since=now,
                )
            ]
            return
        if (
            self.retry_drain_at is not None
            and now < self.retry_drain_at
            and not self.watch.deploy_now
        ):
            self.phase = "deferred"
            if not self.blockers:
                self.blockers = [
                    Blocker(
                        kind="drain",
                        label=f"The app was busy; trying again after {self.retry_drain_at:%H:%M}.",
                        since=now,
                    )
                ]
            return
        retry = self.p.pipeline.backup_retries.get()
        if retry is not None and now < retry.next_at and not self.watch.deploy_now:
            # A later merge meets the same backup: the app that takes it has
            # not changed, so it is not drained for it again yet (CD-18).
            self.phase = "deferred"
            self.blockers = [
                Blocker(
                    kind="backup",
                    label=(
                        f"The backup before the last update failed ({retry.reason});"
                        f" trying again after {retry.next_at:%Y-%m-%d %H:%M} UTC."
                    ),
                    since=now,
                )
            ]
            return
        if not self.p.app.has_token:
            self.phase = "deferred"
            self.blockers = [
                Blocker(
                    kind="config",
                    label=f"{DEPLOY_TOKEN_ENV} is missing from the env file.",
                    since=now,
                )
            ]
            return
        if running is not None and running != target:
            paths = self._paths(running, target)
            if paths is not None and not is_runtime_change(paths):
                self._history_once(target, "no_runtime_change", "only docs changed", now)
                # A red head behind a docs-only fallback stays queued: its
                # checks are read again and it goes in once they pass.
                self.watch.pending = [s for s in self.watch.pending if s != target]
                self.watch.deploy_now = False
                self.phase = "idle"
                return
        manual = self.watch.deploy_now
        outcome = self.p.pipeline.deploy(
            DeployRequest(
                sha=target,
                trigger="manual" if manual else "auto",
                actor=self.manual_actor if manual else None,
                force_jobs=self.force_jobs,
            )
        )
        self._after(outcome)

    def _paths(self, old: str, new: str) -> list[str] | None:
        try:
            return self.p.mirror.changed_paths(old, new)
        except BuildFailed:
            return None

    def _after(self, outcome: Outcome) -> None:
        now = self.clock.now()
        if isinstance(outcome, Deferred):
            self.phase = "deferred"
            self.blockers = outcome.blockers
            if outcome.drain_tried:
                # 5, 10, 20 ... at most 60 minutes between drains.
                self.drains_in_row += 1
                wait = min(60, 5 * 2 ** (self.drains_in_row - 1))
                self.retry_drain_at = now + timedelta(minutes=wait)
            key = deferral_key(outcome)
            manual = self.watch.deploy_now
            if (outcome.drain_tried or any(b.kind not in ("lock",) for b in outcome.blockers)) and (
                manual
                or outcome.exit_failed  # an app stuck in its shutdown always alerts (CD-19)
                or self.p.notifier.due(f"defer:{key}", timedelta(hours=self.s.notice_repeat_hours))
            ):
                self._notify_simple(
                    f"defer-{key}-{now:%Y%m%d%H%M}", "deferred", self.target, outcome.reason
                )
                self._history_once(outcome.sha or "unknown", "deferred", outcome.reason, now)
            return
        record: HistoryRecord = outcome.record
        self.retry_drain_at, self.drains_in_row = None, 0
        self.watch.deploy_now = False
        self.force_jobs = False
        self.manual_actor = None
        backup = self.p.pipeline.backup_retries.get()
        if backup is not None and backup.deploy_id == record.id:
            self.retry_build_at = None  # its own, longer wait applies
        elif record.result == "aborted" and record.kind == "deploy":
            self.aborted_in_row += 1
            wait = self.s.build_retry_minutes * 2 ** min(self.aborted_in_row - 1, 4)
            self.retry_build_at = now + timedelta(minutes=wait)
        else:
            self.retry_build_at = None
            self.aborted_in_row = 0
            if record.kind == "deploy":
                # Only the installed commit leaves the queue. A red head
                # behind a fallback stays, so a passing re-run of its
                # checks installs it without waiting for another merge.
                self.watch.pending = [s for s in self.watch.pending if s != record.sha]
        self.phase = "failed_down" if record.result == "failed_down" else "idle"
        self.deploy_id = None
        if outcome.self_update:
            self.exit_code = SELF_UPDATE_EXIT_CODE
        else:
            self._alert_failed_check()

    def _history_once(self, sha: str, result: str, reason: str | None, now: datetime) -> None:
        """One record per (sha, result, reason): a deferral re-checked every
        minute is recorded once."""
        if any(
            r.result == result and r.sha == sha and (r.reason or "") == (reason or "")
            for r in self.p.history.recent(200)
        ):
            return
        record = HistoryRecord(
            id=f"{result[:3]}-{now:%Y%m%d-%H%M%S}-{sha[:7]}",
            sha=sha,
            started_at=now,
            ended_at=now,
            result=result,  # type: ignore[arg-type]
            reason=reason,
        )
        self.p.history.append(record)

    def _notify_simple(
        self, deploy_id: str, kind, ref: CommitRef | None, reason: str | None
    ) -> None:
        self.p.notifier.send(
            DeployNotice(
                deploy_id=deploy_id,
                kind=kind,
                sha=ref.sha if ref else None,
                pr=ref.pr if ref else None,
                title=ref.title if ref else None,
                reason=reason,
                text=notice_text(kind, ref, reason),
            )
        )

    # ---- inbox commands ----------------------------------------------------------------

    def handle(self, command: ControlCommand) -> None:
        now = self.clock.now()
        inbox = self.p.inbox
        holder = self.p.lock.blocking(now)
        if command.action in ("deploy_now", "rollback", "restart") and holder is not None:
            busy = LockBusy(holder)
            inbox.complete(command, "refused", str(busy), now)
            return
        if command.action == "pause":
            self.p.pause.pause(command.actor, command.reason or "no reason given", now)
            self._notify_simple(
                f"pause-{command.id}", "paused", None, f"by {command.actor}: '{command.reason}'"
            )
            inbox.complete(command, "done", "automatic updates paused", now)
        elif command.action == "resume":
            self.p.pause.resume()
            self._notify_simple(f"resume-{command.id}", "resumed", None, None)
            inbox.complete(command, "done", "automatic updates resumed", now)
        elif command.action == "deploy_now":
            sha = command.sha or self.watch.head
            if sha is None:
                try:
                    sha = self.p.remote.head()
                except HttpUnavailable as exc:
                    inbox.complete(command, "failed", f"GitHub unreachable: {exc}", now)
                    return
            self.watch.pending = [sha]
            self.watch.head = self.watch.head or sha
            self.watch.deploy_now = True
            self.force_jobs = command.force_jobs
            self.manual_actor = command.actor
            self.retry_build_at = None
            inbox.complete(
                command,
                "done",
                f"deploying {sha[:7]} now (the drain still waits for running work)",
                now,
            )
        elif command.action == "rollback":
            inbox.claim(command)
            outcome = self.p.pipeline.manual_rollback(command.actor, command.reason)
            self._complete_with(command, outcome, now)
        elif command.action == "restart":
            inbox.claim(command)
            outcome = self.p.pipeline.restart(command.actor, command.reason)
            self._complete_with(command, outcome, now)

    def _complete_with(self, command: ControlCommand, outcome: Outcome, now: datetime) -> None:
        if isinstance(outcome, Done):
            self.p.inbox.complete(command, *_verdict(outcome.record), now)
            self._after(outcome)
        else:
            self.p.inbox.complete(command, "refused", outcome.reason, now)
            if outcome.exit_failed:
                ref = CommitRef(sha=outcome.sha) if outcome.sha else None
                self._notify_simple(f"exit-{command.id}", "deferred", ref, outcome.reason)
