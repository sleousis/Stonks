"""Lab verify service (roadmap 23.9): rerun lab results from their stored
manifests and report whether they moved.

``verify`` runs in this process (the CLI and the job handler). The API and
the weekly ``lab_verify`` scheduler action queue it as a job of kind
``lab_verify``. With ``alert`` the moved results raise one operator alert
through ``[notify]``.

Every report is kept in ``lab_verify_checks`` (:mod:`stonks.lab.verify_checks`),
so the console can show the last check of a run and label a result stale
(REQ-LAB-STATE-3), and list recent checks (REQ-LAB-REPRO-7).
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.ownership import sees_all
from stonks.app.serialize import UtcText
from stonks.auth.principal import Principal
from stonks.core.progress import counted, step
from stonks.lab.verify import VerifyReport, resolve_target, verify
from stonks.lab.verify_checks import VerifyCheck, VerifyCheckStore
from stonks.logging import get_logger

_log = get_logger("stonks.app.lab_verify")

VERIFY_JOB = "lab_verify"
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
        reports: list[VerifyReport] = []
        checked_at = datetime.now(UTC)
        with self._ctx.state() as state, self._ctx.lake() as lake:
            registry = self._ctx.registry_on(state)
            artifacts = settings.registry.artifacts_dir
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
                    # each run's rescore reports inside its own step
                    with step(f"task-{i}", f"Run {i + 1}", detail=key):
                        reports.append(
                            verify(
                                target,
                                lake=lake,
                                settings=settings,
                                tolerance=tolerance,
                                objectives=self._objectives,
                            )
                        )
                    verifying.advance()
            checked_at = datetime.now(UTC)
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
