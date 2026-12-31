"""ModelVersionService: model versions under one strategy id (roadmap 22.6).

Every transport goes through here: list a strategy's versions and their
event log, queue a retrain (job kind ``model_retrain``, what the scheduler's
``model_retrain`` action runs), read the swap check of a candidate, swap
it in or reject it. A swap evaluates the swap check (``[lifecycle.swap]``)
and hands the report to ``ModelVersionRegistry.swap``, which refuses it
unless the check passed or an override comes with a long enough reason.
An admin can roll back to the version the last swap archived, through the
same logged swap (REQ-STRAT-MODEL-19). Each version shows the data and
code of its fit (``lineage``, REQ-STRAT-MODEL-16).
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, date, datetime
from functools import partial
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import Role
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.ownership import sees_all
from stonks.app.reasons import LongReason
from stonks.app.serialize import UtcText
from stonks.app.strategies import FailingCheck
from stonks.app.strategy_access import require_manager
from stonks.auth.errors import PermissionDenied
from stonks.auth.principal import ApiScope, Principal
from stonks.lifecycle.calibration import calibration_report
from stonks.lifecycle.check import SwapReport, evaluate_swap
from stonks.lifecycle.retrain import (
    FIT_FAILED_MESSAGE,
    RetrainSummary,
    retrain_models,
    retrain_targets,
)
from stonks.logging import get_logger
from stonks.registry.store import GovernanceError
from stonks.registry.versions import (
    ModelVersion,
    ModelVersionRegistry,
    SwapBusy,
    SwapRefused,
    VersionEvent,
)
from stonks.sandbox.boundary import code_strategies_on

RETRAIN_JOB = "model_retrain"

_log = get_logger("stonks.app.model_versions")


class VersionLineageView(BaseModel):
    """What made a version (REQ-STRAT-MODEL-16): the data fingerprint and
    the code identity of its fit. Any part may be unknown (null)."""

    #: The hash of the data fingerprint (``lab.manifest.data_fingerprint``).
    data_hash: str | None = None
    #: First and last day the fingerprint covers.
    data_window: list[str] | None = None
    interval: str | None = None
    #: How many tickers the fingerprint covers.
    tickers: int | None = None
    git_sha: str | None = None
    #: The checkout had uncommitted changes (null outside a checkout).
    git_dirty: bool | None = None
    #: sha256 of the package source.
    source_hash: str | None = None
    stonks_version: str | None = None
    #: sha256 of ``uv.lock``.
    uv_lock: str | None = None


class ModelVersionView(BaseModel):
    strategy_id: str
    version: int
    #: ``live``, ``candidate``, ``archived``, ``rejected`` or ``failed``.
    status: str
    #: The version's model book id (``<strategy>@v<n>``).
    book_id: str
    train_start: date | None
    train_end: date | None
    #: What the fit learned, as the strategy reports it.
    fit: dict[str, Any]
    #: Why the refit failed, in plain words. Null unless it failed.
    error: str | None
    created_by: str
    created_at: UtcText
    updated_at: UtcText
    error_detail: str | None = Field(
        default=None,
        description="The raw error of a failed refit, for admins only: null for everyone else.",
    )
    lineage: VersionLineageView | None = Field(
        default=None,
        description="The data fingerprint and code identity of the fit, null when unknown.",
    )
    can_roll_back: bool = Field(
        default=False,
        description=(
            "This is the version the last swap archived, so an admin can roll back to it."
        ),
    )


class VersionEventView(BaseModel):
    """One row of the append-only version log."""

    id: int
    version: int
    kind: str
    from_status: str | None
    to_status: str
    actor: str
    reason: str
    override: bool
    check_passed: bool | None
    check_report: dict[str, Any] | None
    created_at: UtcText


class SwapCheckView(BaseModel):
    name: str
    passed: bool
    value: float | None
    limit: float | None
    detail: str


class SwapReportView(BaseModel):
    """The swap check of a candidate against the live version (``[lifecycle.swap]``)."""

    strategy_id: str
    version: int
    live_version: int
    passed: bool
    #: Days in the candidate's model book.
    days: int
    candidate_return: float | None
    live_return: float | None
    candidate_drawdown: float | None
    checks: list[SwapCheckView]


class ReliabilityBinView(BaseModel):
    lower: float
    upper: float
    count: int
    mean_forecast: float | None
    observed_rate: float | None


class CalibrationView(BaseModel):
    """Live calibration of a classifier version's probability forecasts
    (roadmap 23.9): Brier score against always forecasting the base rate,
    the reliability table and the expected calibration error. Empty for a
    model that forecasts no probabilities."""

    strategy_id: str
    version: int
    n_forecasts: int
    n_resolved: int
    brier: float | None
    #: Brier score of always forecasting the observed base rate.
    brier_base_rate: float | None
    #: ``1 - brier / brier_base_rate``: above 0 beats the base rate.
    skill: float | None
    base_rate: float | None
    mean_forecast: float | None
    ece: float | None
    bins: list[ReliabilityBinView]


class RetrainRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Refit only these strategies (default: every retrainable strategy of
    #: ``[lifecycle].statuses``).
    strategy_ids: list[str] | None = Field(default=None, max_length=200)
    #: The last day of the training window (default: today).
    as_of: date | None = None
    #: Refit even when a recent fit exists.
    force: bool = False
    #: Tickers to fit on when the artifact records no lab universe
    #: (default: the production universe).
    tickers: list[str] | None = Field(default=None, max_length=5000)


class RetrainOutcomeView(BaseModel):
    strategy_id: str
    #: ``candidate``, ``failed`` or ``skipped``.
    status: str
    version: int | None
    detail: str | None
    train_start: date | None
    train_end: date | None


class RetrainResultView(BaseModel):
    as_of: date
    candidates: int
    failed: int
    skipped: int
    outcomes: list[RetrainOutcomeView]


class VersionChangeRequest(BaseModel):
    """Body of a swap or a reject. Both need a ``reason``. A swap
    without a passing check needs ``override`` plus a ``reason`` of at least
    20 characters."""

    model_config = ConfigDict(extra="forbid")

    reason: LongReason
    override: bool = False


class RollbackRequest(BaseModel):
    """Body of a rollback: a ``reason`` of at least 20 characters (422
    when shorter)."""

    model_config = ConfigDict(extra="forbid")

    reason: LongReason


class SwapRefusedError(ConflictError):
    """A swap the check refused (HTTP 409), with the failing checks."""

    def __init__(
        self, message: str, failures: list[str], checks: list[FailingCheck] | None = None
    ) -> None:
        super().__init__(message)
        self.failures = failures
        self.checks = list(checks or [])

    def problem_extensions(self) -> dict[str, Any]:
        return {"failing_checks": [c.model_dump() for c in self.checks]}


class ModelVersionService:
    def __init__(self, context: AppContext, runner: JobRunner | None = None) -> None:
        """Without ``runner`` (the CLI) jobs can't be queued; ``retrain``
        runs in this process."""
        self._ctx = context
        self._runner = runner
        #: One submit at a time: two requests never both miss the other's job.
        self._submit_lock = threading.Lock()
        if runner is not None:
            runner.register(
                RETRAIN_JOB, self._handle, cancellable=True, operation=False, restart="wait"
            )

    # ---- reads -----------------------------------------------------------------

    def list(self, strategy_id: str, principal: Principal | None = None) -> list[ModelVersionView]:
        """The strategy's versions. The raw error of a failed refit is for
        admins only (REQ-STRAT-XC-2)."""
        admin = sees_all(principal)
        with self._versions() as versions:
            found = _found(lambda: versions.list(strategy_id), strategy_id)
            back = versions.rollback_target(strategy_id)
            return [_view(v, admin=admin, rollback_to=back) for v in found]

    def candidates(self) -> list[ModelVersionView]:
        """Every candidate of a strategy that is not retired."""
        with self._versions() as versions:
            return [_view(v) for v in versions.candidates()]

    def history(
        self, strategy_id: str, principal: Principal | None = None
    ) -> list[VersionEventView]:
        admin = sees_all(principal)
        with self._versions() as versions:
            _found(lambda: versions.ensure_baseline(strategy_id), strategy_id)
            return [_event_view(e, admin=admin) for e in versions.history(strategy_id)]

    def check(self, strategy_id: str, version: int) -> SwapReportView:
        with self._ctx.state() as state:
            versions = self._on(state)
            report = _found(
                lambda: evaluate_swap(
                    state, versions, strategy_id, version, self._ctx.settings.lifecycle.swap
                ),
                f"{strategy_id} v{version}",
            )
        return _report_view(report)

    def calibration(self, strategy_id: str, version: int) -> CalibrationView:
        """Brier score and reliability of one version's live forecasts."""
        with self._ctx.state() as state:
            versions = self._on(state)
            _found(lambda: versions.get(strategy_id, version), f"{strategy_id} v{version}")
            report = calibration_report(state, strategy_id, version)
        return CalibrationView.model_validate(report.as_dict())

    # ---- governed writes ---------------------------------------------------------

    def swap(
        self,
        strategy_id: str,
        version: int,
        *,
        actor: str,
        reason: str | None = None,
        override: bool = False,
        principal: Principal | None = None,
    ) -> ModelVersionView:
        """Make candidate ``version`` live after the swap check (or an
        override). Everyone on the strategy then trades the new model, so a
        signed-in ``principal`` must be its author or an admin. Refused
        while a real tick runs or the intraday engine runs a session that
        trades the strategy: the swap takes effect at the next tick or
        session, never inside one (REQ-STRAT-XA-6)."""
        with self._ctx.state() as state:
            self._guard(state, principal, strategy_id)
            self._refuse_in_engine_session(strategy_id)
            versions = self._on(state)
            report = _found(
                lambda: evaluate_swap(
                    state, versions, strategy_id, version, self._ctx.settings.lifecycle.swap
                ),
                f"{strategy_id} v{version}",
            )
            try:
                with state.transaction():
                    event = versions.swap(
                        strategy_id,
                        version,
                        actor=actor,
                        reason=reason,
                        check_report=report,
                        override=override,
                    )
                    _audit(
                        state,
                        event.actor,
                        "model_version.swap",
                        strategy_id,
                        {
                            "version": version,
                            "reason": reason,
                            "override": event.override,
                            "lineage": versions.get(strategy_id, version).lineage,
                        },
                    )
            except SwapRefused as exc:
                failing = [c for c in report.checks if not c.passed]
                raise SwapRefusedError(
                    str(exc),
                    [f"{c.name}: {c.detail}" for c in failing],
                    [
                        FailingCheck(name=c.name, detail=c.detail, value=c.value, limit=c.limit)
                        for c in failing
                    ],
                ) from None
            except SwapBusy as exc:
                raise ConflictError(str(exc)) from None
            except GovernanceError as exc:
                raise ValidationError(str(exc)) from None
            _log.info(
                "model_version.swapped",
                strategy_id=strategy_id,
                version=version,
                actor=event.actor,
                override=event.override,
                check_passed=event.check_passed,
            )
            return _view(versions.get(strategy_id, version))

    def rollback(
        self,
        strategy_id: str,
        version: int,
        *,
        actor: str,
        reason: str,
        principal: Principal | None = None,
    ) -> ModelVersionView:
        """Make ``version``, the one the last swap archived, live again
        (REQ-STRAT-MODEL-19). Admins only, with a reason of at least 20
        characters, through the same logged swap. Refused like a swap while
        a real tick or an engine session that trades the strategy runs."""
        if principal is not None and not (
            principal.role is Role.ADMIN and principal.has(ApiScope.ADMIN)
        ):
            raise PermissionDenied("only an admin can roll back a model")
        with self._ctx.state() as state:
            self._guard(state, principal, strategy_id)
            self._refuse_in_engine_session(strategy_id)
            versions = self._on(state)
            try:
                with state.transaction():
                    event = _found(
                        lambda: versions.rollback(strategy_id, version, actor=actor, reason=reason),
                        f"{strategy_id} v{version}",
                    )
                    _audit(
                        state,
                        event.actor,
                        "model_version.rollback",
                        strategy_id,
                        {
                            "version": version,
                            "reason": reason,
                            "lineage": versions.get(strategy_id, version).lineage,
                        },
                    )
            except SwapBusy as exc:
                raise ConflictError(str(exc)) from None
            except GovernanceError as exc:
                raise ValidationError(str(exc)) from None
            _log.info(
                "model_version.rolled_back",
                strategy_id=strategy_id,
                version=version,
                actor=event.actor,
            )
            return _view(versions.get(strategy_id, version))

    def _refuse_in_engine_session(self, strategy_id: str) -> None:
        """``ConflictError`` while the intraday engine runs a session with
        ``strategy_id`` in one of its books: the engine loads its strategies
        once per session, and a restart inside it would load the new one."""
        from stonks.engine.control import EngineControl
        from stonks.engine.settings import control_dir_for

        settings = self._ctx.settings
        if not any(strategy_id in b.strategy_ids for b in settings.engine.books):
            return
        control = EngineControl(control_dir_for(settings.engine, settings.state.path))
        if control.running():
            raise ConflictError(
                f"a model swap cannot start: the intraday engine is running a session that"
                f" trades {strategy_id}; swap after the session ends"
            )

    def reject(
        self,
        strategy_id: str,
        version: int,
        *,
        actor: str,
        reason: str | None,
        principal: Principal | None = None,
    ) -> ModelVersionView:
        with self._ctx.state() as state:
            self._guard(state, principal, strategy_id)
            versions = self._on(state)
            try:
                with state.transaction():
                    _found(
                        lambda: versions.reject(
                            strategy_id, version, actor=actor, reason=reason or ""
                        ),
                        f"{strategy_id} v{version}",
                    )
                    _audit(
                        state,
                        actor,
                        "model_version.reject",
                        strategy_id,
                        {"version": version, "reason": reason},
                    )
            except GovernanceError as exc:
                raise ValidationError(str(exc)) from None
            return _view(versions.get(strategy_id, version))

    # ---- retraining --------------------------------------------------------------

    def submit_retrain(
        self,
        request: RetrainRequest,
        *,
        actor: str,
        owner_id: str | None = None,
        principal: Principal | None = None,
    ) -> Job:
        """Queue a retrain, or return the queued or running job that already
        retrains every strategy asked for (REQ-STRAT-LIM-5). When that job
        belongs to someone else ``principal`` may not see, nothing starts
        and a :class:`ConflictError` says so."""
        if self._runner is None:  # pragma: no cover - wiring error
            raise ConflictError("no job runner: retrain in this process instead")
        params = {**request.model_dump(mode="json"), "actor": actor}
        with self._submit_lock:
            busy = self._covering_job(request.strategy_ids)
            if busy is None:
                return self._runner.submit(RETRAIN_JOB, params, owner_id=owner_id)
        _log.info("model_version.retrain_joined", job_id=busy.id, actor=actor)
        if not sees_all(principal) and busy.owner_id != owner_id:
            raise ConflictError(
                "this is already being retrained by a job someone else started. "
                "The new version shows here when it ends"
            )
        return busy

    def _covering_job(self, strategy_ids: Sequence[str] | None) -> Job | None:
        """The oldest pending retrain job that covers the whole request."""
        assert self._runner is not None
        pending = self._runner.store.pending([RETRAIN_JOB])
        if not pending:
            return None
        settings = self._ctx.settings.lifecycle
        with self._ctx.state() as state:
            registry = self._ctx.registry_on(state)
            wanted = retrain_targets(registry, settings, strategy_ids)
            for job in pending:
                named = job.params.get("strategy_ids") or None
                if named is None and not strategy_ids:
                    return job
                if wanted and wanted <= retrain_targets(registry, settings, named):
                    return job
        return None

    def retrain(
        self,
        request: RetrainRequest,
        *,
        actor: str,
        checkpoint: Callable[[], None] | None = None,
    ) -> RetrainResultView:
        """Refit now, in this process (the job handler and the CLI)."""
        settings = self._ctx.settings
        as_of = request.as_of or datetime.now(UTC).date()
        with self._ctx.state() as state, self._ctx.lake() as lake:
            registry = self._ctx.registry_on(state)
            universe = request.tickers or _production_universe(lake, settings, as_of)
            try:
                summary = retrain_models(
                    state,
                    lake,
                    registry,
                    settings.lifecycle,
                    as_of=as_of,
                    universe=universe,
                    strategy_ids=request.strategy_ids,
                    force=request.force,
                    actor=actor,
                    parallel=settings.lab.parallel,
                    checkpoint=checkpoint,
                    process_setup=_process_setup(settings),
                )
            except KeyError as exc:
                raise NotFoundError(f"no strategy with id {exc.args[0]!r}") from None
        return _result_view(summary)

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> RetrainResultView:
        actor = str(params.pop("actor", None) or "api")
        return self.retrain(
            RetrainRequest.model_validate(params), actor=actor, checkpoint=ctx.check_cancelled
        )

    # ---- internals ---------------------------------------------------------------

    @staticmethod
    def _guard(state: Any, principal: Principal | None, strategy_id: str) -> None:
        if principal is None:  # the shell
            return
        if not state.sql("SELECT 1 FROM strategies WHERE id = ?", [strategy_id]):
            raise NotFoundError(f"no strategy or version {strategy_id!r}")
        require_manager(state, principal, strategy_id)

    def _on(self, state: Any) -> ModelVersionRegistry:
        return ModelVersionRegistry.on(self._ctx.registry_on(state))

    @contextmanager
    def _versions(self) -> Iterator[ModelVersionRegistry]:
        with self._ctx.state() as state:
            yield self._on(state)


def _process_setup(settings: Any) -> Callable[[], object] | None:
    """What a fit's own process runs first: the import hook of the code
    strategies, when the app allows them (their code still runs only in the
    sandbox)."""
    if not code_strategies_on(settings):
        return None
    from stonks.app.user_strategies import install_for

    return partial(install_for, settings)


def _found[T](fn: Callable[[], T], what: str) -> T:
    try:
        return fn()
    except KeyError:
        raise NotFoundError(f"no strategy or version {what!r}") from None


def _production_universe(lake: Any, settings: Any, as_of: date) -> list[str]:
    configured = settings.production.universe
    if not isinstance(configured, str):
        return list(configured)
    from stonks.production.universe import production_tickers

    try:
        return production_tickers(lake, configured, as_of)
    except Exception as exc:  # an unrefreshed universe: fit on the lab universes only
        _log.warning("model_version.universe_unresolved", universe_id=configured, error=str(exc))
        return []


def _audit(state: Any, actor: str, action: str, strategy_id: str, details: dict[str, Any]) -> None:
    """The ``audit_log`` twin of a ``model_version_events`` row."""
    AuditLog(state).record(actor, action, "strategy", strategy_id, details=details)


def _view(
    v: ModelVersion, *, admin: bool = False, rollback_to: int | None = None
) -> ModelVersionView:
    return ModelVersionView(
        strategy_id=v.strategy_id,
        version=v.version,
        status=v.status,
        book_id=v.book_id,
        train_start=v.train_start,
        train_end=v.train_end,
        fit=v.fit,
        error=v.error,
        error_detail=v.error_detail if admin else None,
        created_by=v.created_by,
        created_at=v.created_at,
        updated_at=v.updated_at,
        lineage=None if v.lineage is None else VersionLineageView.model_validate(v.lineage),
        can_roll_back=v.status == "archived" and v.version == rollback_to,
    )


def _event_view(e: VersionEvent, *, admin: bool = False) -> VersionEventView:
    # Failures logged before migration 112 hold the raw error as their reason.
    reason = e.reason if admin or e.kind != "fail" else FIT_FAILED_MESSAGE
    return VersionEventView(
        id=e.id,
        version=e.version,
        kind=e.kind,
        from_status=e.from_status,
        to_status=e.to_status,
        actor=e.actor,
        reason=reason,
        override=e.override,
        check_passed=e.check_passed,
        check_report=e.check_report,
        created_at=e.created_at,
    )


def _report_view(r: SwapReport) -> SwapReportView:
    return SwapReportView(
        strategy_id=r.strategy_id,
        version=r.version,
        live_version=r.live_version,
        passed=r.passed,
        days=r.days,
        candidate_return=r.candidate_return,
        live_return=r.live_return,
        candidate_drawdown=r.candidate_drawdown,
        checks=[SwapCheckView(**c.as_dict()) for c in r.checks],
    )


def _result_view(summary: RetrainSummary) -> RetrainResultView:
    return RetrainResultView.model_validate(summary.as_dict())
