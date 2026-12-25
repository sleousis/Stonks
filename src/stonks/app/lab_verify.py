"""Lab verify service (roadmap 23.9): rerun lab results from their stored
manifests and report whether they moved.

``verify`` runs in this process (the CLI and the job handler). The API and
the weekly ``lab_verify`` scheduler action queue it as a job of kind
``lab_verify``. With ``alert`` the moved results raise one operator alert
through ``[notify]``.

Every report is kept in ``lab_verify_checks`` (:mod:`stonks.lab.verify_checks`),
so the console can show the last check of a run and label a result stale
(REQ-LAB-STATE-3), and list recent checks (REQ-LAB-REPRO-7).

A strategy that turns active gets a kept lake snapshot from a
``lab_strategy_snapshot`` job (REQ-LAB-REPRO-9, :mod:`stonks.lab.strategy_snapshots`),
so promotion never waits on a lake copy; the weekly job takes the missing
ones. ``on_snapshot`` rescores strategies on their kept snapshot instead of
the live lake. Those reports are returned but not kept as checks: a rescore
on old data says nothing about today's data, so it never sets or clears the
stale label.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from contextlib import nullcontext
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.ownership import sees_all
from stonks.app.serialize import UtcText
from stonks.app.universe_access import UniverseAccess
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted, step
from stonks.lab.strategy_snapshots import StrategySnapshots
from stonks.lab.trials import TrialLedger
from stonks.lab.verify import VerifyReport, VerifyTarget, resolve_target, verify
from stonks.lab.verify_checks import VerifyCheck, VerifyCheckStore
from stonks.logging import get_logger
from stonks.ops import disk

_log = get_logger("stonks.app.lab_verify")

VERIFY_JOB = "lab_verify"
#: Takes the kept lake snapshot of strategies that turned active.
SNAPSHOT_JOB = "lab_strategy_snapshot"
#: The job parameter that carries who asked (not part of the request body).
_BY = "requested_by"


class VerifyRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Lab run ids or strategy ids. Empty: every strategy of
    #: ``[lab.verify].statuses``.
    targets: list[str] = Field(default_factory=list, max_length=200)
    #: Overrides ``[lab.verify].tolerance``.
    tolerance: float | None = Field(default=None, ge=0.0)
    #: Raise an operator alert when a result moved (the weekly job does).
    alert: bool = False
    #: Rescore strategies on their kept lake snapshot, not the live lake
    #: (REQ-LAB-REPRO-9). Not kept as checks.
    on_snapshot: bool = False
    #: First take the kept snapshot of active strategies that have none
    #: (the weekly job does).
    take_missing_snapshots: bool = False
    #: Also rerun each result's whole survival suite from its manifest and
    #: list the tests whose pass or fail changed (REQ-LAB-REPRO-8). Slow:
    #: it runs every robustness test again.
    suite: bool = False


class SnapshotRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Strategies to snapshot now (only active ones are). Empty: every
    #: active strategy that has no snapshot yet.
    strategy_ids: list[str] = Field(default_factory=list, max_length=200)


class SnapshotResultView(BaseModel):
    """What a snapshot run did (REQ-LAB-REPRO-9)."""

    taken: list[str] = Field(default_factory=list)
    #: Not taken: no room under ``snapshot_max_gb``, or too little free disk
    #: left after it (the floor of the health check).
    full: list[str] = Field(default_factory=list)
    #: Strategies whose snapshot was removed to make room.
    removed: list[str] = Field(default_factory=list)


class SuiteCheckView(BaseModel):
    """One robustness test of a suite rerun (REQ-LAB-REPRO-8)."""

    test_id: str
    #: Pass or fail as the run stored it, null when it kept no result.
    stored_passed: bool | None
    #: Pass or fail on the rerun, null when the test could not run again.
    current_passed: bool | None
    #: True when the two differ.
    changed: bool
    #: Why it could not be compared, in plain words.
    note: str | None = None


class VerifyReportView(BaseModel):
    target: str
    kind: str
    class_path: str
    run_id: str | None
    objective: str | None
    tolerance: float
    stored_score: float | None
    current_score: float | None
    score_delta: float | None
    #: The score moved beyond the tolerance, or could no longer be scored.
    moved: bool
    #: Bars or corporate actions the run read changed since (a restatement).
    data_changed: bool | None
    changed_tickers: list[str]
    #: Tickers whose point-in-time statement versions changed (restated).
    restated_tickers: list[str] = Field(default_factory=list)
    config_changed: bool | None
    code_changed: bool | None
    #: The code identity the run recorded and today's (a short git sha, else
    #: ``source <hash>``).
    code_from: str | None = None
    code_to: str | None = None
    #: "Code changed since this run: <then> to <now>", said before the
    #: scores (REQ-LAB-REPRO-10). Null when the code is the same.
    code_note: str | None = None
    #: The stored universe's membership in the run's window changed since
    #: (REQ-UNIV-SET-19). Null for a ticker list or an older run.
    universe_changed: bool | None = None
    universe_changed_tickers: list[str] = Field(default_factory=list)
    #: The data under the result changed: the score moved, or the data or
    #: the universe it read changed (REQ-LAB-STATE-3).
    stale: bool = False
    #: The backup the lake was restored from after the run, if any: a score
    #: that moved may come from the older data the restore put back.
    restored_since_run: str | None = None
    #: The backup the lake had last been restored from when the run read it.
    run_on_restored_lake: str | None = None
    #: The kept snapshot it was rescored on (REQ-LAB-REPRO-9), null for the
    #: live lake.
    snapshot: str | None = None
    #: The suite was rerun (``suite`` on the request).
    suite_checked: bool = False
    #: Each rerun test: stored and current pass or fail, and a note when it
    #: could not be compared. Empty when the suite was not rerun.
    suite: list[SuiteCheckView] = Field(default_factory=list)
    #: The tests whose pass or fail changed; any makes the result moved.
    suite_changed: list[str] = Field(default_factory=list)
    error: str | None


class VerifyResultView(BaseModel):
    checked: int
    moved: list[str]
    reports: list[VerifyReportView]
    alerted: bool = False
    #: When this verify ran.
    checked_at: UtcText | None = None


class VerifyCheckView(BaseModel):
    """One stored check of one result (REQ-LAB-REPRO-7)."""

    id: int
    checked_at: UtcText
    report: VerifyReportView


class VerifyChecksView(BaseModel):
    checks: list[VerifyCheckView]


class LabVerifyService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner | None = None,
        *,
        objectives: dict[str, Callable[[], Any]] | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._objectives = objectives
        if runner is not None:
            runner.register(
                VERIFY_JOB, self._handle, cancellable=True, operation=False, restart="wait"
            )
            runner.register(
                SNAPSHOT_JOB,
                self._handle_snapshot,
                cancellable=True,
                operation=False,
                restart="wait",
            )

    def submit(self, request: VerifyRequest, *, owner_id: str | None = None) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise ConflictError("no job runner: verify in this process instead")
        params = {**request.model_dump(mode="json"), _BY: owner_id}
        return self._runner.submit(VERIFY_JOB, params, owner_id=owner_id)

    def checks(
        self, principal: Principal | None, *, target: str | None = None, limit: int = 50
    ) -> VerifyChecksView:
        """The newest stored checks first, of one run or strategy when given.
        Shared like the trial ledger, but the tickers a check names are shown
        only to the person who asked for it and to admins: they may be the
        members of a universe the reader cannot see (REQ-UNIV-OPEN-5)."""
        with self._ctx.state() as state:
            found = VerifyCheckStore(state).recent(target=target, limit=limit)
        admin = sees_all(principal)
        me = principal.user_id if principal is not None else None
        return VerifyChecksView(
            checks=[
                _check_view(c, names=admin or (me is not None and c.checked_by == me))
                for c in found
            ]
        )

    def verify(
        self,
        request: VerifyRequest,
        *,
        checkpoint: Callable[[], None] | None = None,
        requested_by: str | None = None,
    ) -> VerifyResultView:
        """Rerun each target now and keep every report. ``NotFoundError``
        for an unknown explicit target."""
        settings = self._ctx.settings
        cfg = settings.lab.verify
        tolerance = cfg.tolerance if request.tolerance is None else request.tolerance
        if request.take_missing_snapshots:
            try:
                self.keep_snapshots(checkpoint=checkpoint)
            except Exception as exc:  # the check still runs
                _log.error("lab.verify.snapshots_failed", error=str(exc))
        reports: list[VerifyReport] = []
        checked_at = SYSTEM_CLOCK.now()
        snapshots = self._snapshots() if request.on_snapshot else None
        live = nullcontext(None) if request.on_snapshot else self._ctx.lake()
        with self._ctx.state() as state, live as lake:
            registry = self._ctx.registry_on(state)
            artifacts = settings.registry.artifacts_dir
            hidden = _HiddenUniverses(self._ctx, requested_by)
            targets = list(request.targets) or [
                h.id for status in cfg.statuses for h in registry.list_all(status)
            ]
            with step("verify", "Verifying", total=len(targets), unit="run") as verifying:
                for i, key in enumerate(targets):
                    if checkpoint is not None:
                        checkpoint()
                    verifying.detail(key)
                    try:
                        target = resolve_target(state, registry, artifacts, key)
                    except KeyError:
                        if request.targets:
                            raise NotFoundError(f"no lab run or strategy {key!r}") from None
                        verifying.advance()
                        continue
                    if snapshots is not None:
                        report = self._verify_on_snapshot(
                            snapshots,
                            target,
                            explicit=bool(request.targets),
                            tolerance=tolerance,
                            suite=request.suite,
                            ledger=TrialLedger(state, artifacts),
                        )
                        if report is not None:
                            reports.append(hidden.clean(target, report))
                        verifying.advance()
                        continue
                    # each run's rescore reports inside its own step
                    with step(f"task-{i}", f"Run {i + 1}", detail=key):
                        report = verify(
                            target,
                            lake=lake,
                            settings=settings,
                            tolerance=tolerance,
                            objectives=self._objectives,
                            suite=request.suite,
                            ledger=TrialLedger(state, artifacts),
                        )
                        reports.append(hidden.clean(target, report))
                    verifying.advance()
            checked_at = SYSTEM_CLOCK.now()
            if snapshots is None:  # a rescore on old data is no check of today's
                try:
                    VerifyCheckStore(state).record(
                        [r.as_dict() for r in reports], checked_by=requested_by, now=checked_at
                    )
                except Exception as exc:  # the result still reaches the caller
                    _log.error("lab.verify.record_failed", error=str(exc))
        moved = [r.target for r in reports if r.moved]
        alerted = bool(request.alert and moved) and self._alert(reports)
        return VerifyResultView(
            checked=len(reports),
            moved=moved,
            reports=[VerifyReportView.model_validate(r.as_dict()) for r in reports],
            alerted=alerted,
            checked_at=checked_at.isoformat(timespec="seconds"),
        )

    def _verify_on_snapshot(
        self,
        snapshots: StrategySnapshots,
        target: Any,
        *,
        explicit: bool,
        tolerance: float,
        suite: bool = False,
        ledger: TrialLedger | None = None,
    ) -> VerifyReport | None:
        """Rescore one strategy on its kept snapshot, opened read-only.
        ``None`` for a strategy without one in a sweep."""
        if target.kind != "strategy":
            raise ValidationError(
                f"{target.target!r} is a lab run: kept snapshots belong to strategies,"
                " name the strategy instead"
            )
        kept = snapshots.latest(target.target)
        if kept is None:
            if explicit:
                raise ConflictError(f"strategy {target.target!r} has no kept snapshot yet")
            return None
        lake = kept.open()
        try:
            report = verify(
                target,
                lake=lake,
                settings=self._ctx.settings,
                tolerance=tolerance,
                objectives=self._objectives,
                suite=suite,
                ledger=ledger,
            )
        finally:
            lake.close()
        return dataclasses.replace(report, snapshot=kept.name)

    # ---- kept snapshots (REQ-LAB-REPRO-9) ----------------------------------------

    def _snapshots(self) -> StrategySnapshots:
        settings = self._ctx.settings
        cfg = settings.lab.verify
        return StrategySnapshots(
            cfg.snapshot_root(settings.lake.path), max_bytes=cfg.snapshot_max_bytes
        )

    def snapshot_after_promotion(self, strategy_id: str) -> None:
        """Queue the snapshot of a strategy that just turned active. Never
        raises: a promotion does not wait on, or fail for, a lake copy."""
        if self._runner is None or not self._ctx.settings.lab.verify.keep_snapshots:
            return
        try:
            self._runner.submit(SNAPSHOT_JOB, {"strategy_ids": [strategy_id]})
        except Exception as exc:  # the weekly job takes it instead
            _log.warning("lab.snapshot.submit_failed", strategy_id=strategy_id, error=str(exc))

    def keep_snapshots(
        self,
        strategy_ids: list[str] | None = None,
        *,
        checkpoint: Callable[[], None] | None = None,
    ) -> SnapshotResultView:
        """Take the kept snapshot of the named strategies that are active
        (a new one replaces the older), or of every active strategy that has
        none. Retired strategies' snapshots are removed oldest first while
        the store is over its cap. No snapshot is taken without room under
        the cap, or when it would leave less free disk than the health check
        asks for: a full disk would stop the lake itself."""
        settings = self._ctx.settings
        if not settings.lab.verify.keep_snapshots:
            return SnapshotResultView()
        store = self._snapshots()
        with self._ctx.state() as state:
            statuses = {h.id: str(h.status) for h in self._ctx.registry_on(state).list_all()}
        active = [sid for sid, status in statuses.items() if status == "active"]
        if strategy_ids:
            wanted = [sid for sid in dict.fromkeys(strategy_ids) if statuses.get(sid) == "active"]
        else:
            wanted = [sid for sid in active if store.latest(sid) is None]
        result = SnapshotResultView()
        result.removed += [k.strategy_id for k in store.prune(statuses)]
        if not wanted:
            return result
        estimate = _file_size(settings.lake.path)
        with self._ctx.lake() as lake:
            for sid in wanted:
                if checkpoint is not None:
                    checkpoint()
                health = settings.production.health
                floor = disk.check_floor(
                    store.root,
                    min_pct=health.min_free_disk_pct,
                    min_gb=health.min_free_disk_gb,
                    taking=estimate,
                )
                if not floor.ok or store.usage_bytes() + estimate > store.max_bytes:
                    _log.warning(
                        "lab.snapshot.full",
                        strategy_id=sid,
                        max_bytes=store.max_bytes,
                        disk=floor.problem,
                    )
                    result.full.append(sid)
                    continue
                store.take(sid, lake)
                result.taken.append(sid)
                result.removed += [k.strategy_id for k in store.prune(statuses)]
        return result

    def _handle_snapshot(self, params: dict[str, Any], ctx: JobContext) -> SnapshotResultView:
        request = SnapshotRequest.model_validate(params)
        return self.keep_snapshots(request.strategy_ids or None, checkpoint=ctx.check_cancelled)

    def _alert(self, reports: list[VerifyReport]) -> bool:
        from stonks.notify import Notification, notifier_from_settings

        moved = [r for r in reports if r.moved]
        lines = [
            f"{r.target}: score {_num(r.stored_score)} -> {_num(r.current_score)}"
            + (f", data changed {', '.join(r.changed_tickers[:5])}" if r.changed_tickers else "")
            + (f", restated {', '.join(r.restated_tickers[:5])}" if r.restated_tickers else "")
            + (f", data restored from {r.restored_since_run}" if r.restored_since_run else "")
            for r in moved
        ]
        try:
            notifier_from_settings(self._ctx.settings).notify(
                Notification(
                    level="warning",
                    title=f"Lab check: {counted(len(moved), 'result')} moved",
                    message="; ".join(lines),
                    fields={"moved": [r.target for r in moved]},
                )
            )
        except Exception as exc:  # notifiers should not raise, guard anyway
            _log.error("lab.verify.alert_failed", error=str(exc))
            return False
        return True

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> VerifyResultView:
        params = dict(params)
        by = params.pop(_BY, None)
        return self.verify(
            VerifyRequest.model_validate(params),
            checkpoint=ctx.check_cancelled,
            requested_by=str(by) if by else None,
        )


#: The ticker lists of a report, left out for a reader who may not see them.
_NAMES = ("changed_tickers", "restated_tickers", "universe_changed_tickers")


class _HiddenUniverses:
    """Leaves the tickers out of a report on a universe its requester may not
    see: they are that universe's members (REQ-UNIV-OPEN-5). Anybody may check
    any result again, so this is asked per result. Work nobody asked for by
    name (the shell, the weekly job) acts for the system."""

    def __init__(self, context: AppContext, user_id: str | None) -> None:
        self._access = UniverseAccess(context)
        self._user_id = user_id
        self._seen: dict[str, bool] = {}

    def clean(self, target: VerifyTarget, report: VerifyReport) -> VerifyReport:
        dataset = target.manifest.get("dataset")
        universe_id = dataset.get("universe_id") if isinstance(dataset, dict) else None
        if self._user_id is None or not isinstance(universe_id, str):
            return report
        if universe_id not in self._seen:
            try:
                self._access.check_user(self._user_id, universe_id)
                self._seen[universe_id] = True
            except NotFoundError:
                self._seen[universe_id] = False
        if self._seen[universe_id]:
            return report
        return dataclasses.replace(
            report, changed_tickers=[], restated_tickers=[], universe_changed_tickers=[]
        )


def _check_view(check: VerifyCheck, *, names: bool = True) -> VerifyCheckView:
    report = {
        "target": check.target,
        "kind": check.kind,
        "class_path": "",
        "run_id": check.run_id,
        "objective": None,
        "tolerance": 0.0,
        "stored_score": check.stored_score,
        "current_score": check.current_score,
        "score_delta": None,
        "moved": check.moved,
        "data_changed": None,
        "changed_tickers": [],
        "config_changed": None,
        "code_changed": None,
        "error": None,
        **{k: v for k, v in check.report.items() if k in VerifyReportView.model_fields},
        "stale": check.stale,
    }
    if not names:
        for key in _NAMES:
            report[key] = []
    return VerifyCheckView(
        id=check.id,
        checked_at=check.checked_at,
        report=VerifyReportView.model_validate(report),
    )


def _num(value: float | None) -> str:
    return "-" if value is None else f"{value:.3f}"


def _file_size(path: Any) -> int:
    """The lake file's size, what a snapshot of it may take at most."""
    try:
        return Path(path).stat().st_size
    except OSError:
        return 0
