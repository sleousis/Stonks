"""The backfill's daily top-up inside the running app (``backfill_topup``).

Once the full EODHD backfill is done, the app runs on its lake, and DuckDB
allows one writing process per file. So the phases that keep that lake
current (by default ``daily_topup``: one bulk call per exchange and day for
every ticker whose history is stored) run here, as a job on the server's
``lake_write`` lane, never as a second process. The scheduler's
``backfill_topup`` job starts it (off by default, docs/runbooks/switch-lake.md).

The run never sleeps through the vendor's daily reset: it stops when the
budget, the call cap or the work runs out, and the next run resumes where it
stopped (``until_budget``).
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError, ValidationError
from stonks.app.jobs import Job, JobContext, JobParked, JobRunner
from stonks.app.reasons import PersonReason, person_reason
from stonks.app.universes import LAKE_WRITE_LANE
from stonks.auth.principal import Principal
from stonks.config import Settings
from stonks.core.progress import step
from stonks.ingest.sources.base import DataSource
from stonks.logging import get_logger

_log = get_logger("stonks.app.backfill_topup")

BACKFILL_TOPUP_JOB = "backfill_topup"

#: What the job tops up when its params name no phases.
DEFAULT_TOPUP_PHASES: tuple[str, ...] = ("daily_topup",)


class BackfillTopupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Backfill phase ids to run (default :data:`DEFAULT_TOPUP_PHASES`).
    phases: list[str] | None = None
    #: Only units of these exchange codes, e.g. ``["US", "LSE"]``.
    exchanges: list[str] | None = None
    #: Stop after this many API calls in this run.
    max_calls: int | None = Field(default=None, ge=1)


class BackfillTopupStart(BackfillTopupRequest):
    """``POST /api/ingest/backfill/topup``: what to top up, and why."""

    reason: PersonReason = None


class BackfillTopupView(BaseModel):
    #: ``finished``, ``budget``, ``cap`` or ``waiting`` (retries pending).
    stopped: str
    detail: str
    phases: list[str]
    units_done: int
    units_failed: int
    units_retry: int
    calls: int


def _utcnow() -> datetime:
    return datetime.now(UTC)


def default_runtime() -> tuple[Callable[[], datetime], Callable[[float], None]]:
    """The clock and sleep a run uses (a seam for tests)."""
    return _utcnow, time.sleep


def default_source(settings: Settings) -> DataSource:
    """The metered EODHD source the backfill reads, tuned like the CLI's."""
    from stonks.ingest.sources.registry import SourceConfigError, build_eodhd

    cfg = settings.ingest.backfill
    try:
        return build_eodhd(
            settings.sources, metadata_workers=cfg.network_threads, news_limit=cfg.news_limit
        )
    except SourceConfigError as exc:
        raise ConfigurationError(str(exc)) from exc


def check_request(settings: Settings, request: BackfillTopupRequest) -> list[str]:
    """The phase ids to run, after the checks that need no store: a plan
    with full history and bulk data, and phases the backfill knows."""
    from stonks.ingest.backfill.registry import select_phases
    from stonks.ingest.backfill.service import BackfillSetupError, check_plan

    try:
        check_plan("eodhd", settings.ensure.plans)
    except BackfillSetupError as exc:
        raise ConfigurationError(str(exc)) from exc
    try:
        phases = select_phases(request.phases or DEFAULT_TOPUP_PHASES)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return [p.phase_id for p in phases]


def run_topup(
    settings: Settings,
    lake: Any,
    state: Any,
    request: BackfillTopupRequest,
    *,
    source: DataSource,
    clock: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] | None = None,
    stop: Callable[[], bool] | None = None,
) -> BackfillTopupView:
    """Run the top-up phases over an open ``lake`` and state DB. The
    caller owns both (the server's connection, or the local backend's).
    ``stop`` is asked between batches: once true the run ends after the
    batch in hand with ``stopped="stopped"`` and no unit left in flight."""
    from stonks.ingest.backfill.service import (
        build_runner,
        free_source_factory,
        make_pipeline_factory,
    )
    from stonks.ingest.backfill.state import BackfillState

    phases = check_request(settings, request)
    if clock is None or sleep is None:
        default_clock, default_sleep = default_runtime()
        clock = clock or default_clock
        sleep = sleep or default_sleep
    bstate = BackfillState(state, clock=clock)
    if not bstate.ready():
        raise ConfigurationError(
            "the state database has no backfill tables: run `stonks db init` on this data folder"
        )
    if not {"instruments", "bars"} <= set(lake.tables()):
        raise ConfigurationError("the lake is not migrated: run `stonks db init`")
    cfg = settings.ingest.backfill
    runner, _budget = build_runner(
        source=source,
        lake=lake,
        state=bstate,
        settings=cfg,
        make_pipeline=make_pipeline_factory(
            lake,
            settings.ingest.quality,
            settings.ensure.adjustment_tolerance,
            clock=clock,
            state_path=settings.state.path,
        ),
        phases=phases,
        exchanges=request.exchanges or None,
        max_calls=request.max_calls,
        until_budget=True,
        clock=clock,
        sleep=sleep,
        sources=free_source_factory(settings.sources),
        should_stop=stop,
    )
    report = runner.run()
    if report.units_done:
        _watch_holdings(settings, lake, state, clock())
    return BackfillTopupView(
        stopped=report.stopped,
        detail=report.detail,
        phases=phases,
        units_done=report.units_done,
        units_failed=report.units_failed,
        units_retry=report.units_retry,
        calls=report.calls,
    )


def _watch_holdings(settings: Settings, lake: Any, state: Any, now: datetime) -> None:
    """REQ-LEAD-BRK-14: a holding outside the trading universe gets its price
    here, so its owner hears tonight that it no longer trades, not after the
    next trading run. Never fails the top-up."""
    from stonks.production.live.holdings_watch import watch_holdings
    from stonks.production.not_trading import fetched_every_evening

    try:
        day = now.astimezone(UTC).date()
        daily = fetched_every_evening(lake, settings.production.universe, day)
        watch_holdings(state, lake, day, daily=daily, now=now)
    except Exception as exc:
        _log.warning("topup.holdings_watch_failed", error=str(exc))


class _TopupCursor(BaseModel):
    """The counts of the parts of a top-up before a restart."""

    units_done: int = 0
    units_failed: int = 0
    units_retry: int = 0
    calls: int = 0
    #: Units still to do when it parked (for the job's row).
    units_left: int = 0

    @classmethod
    def of(cls, job: JobContext | None) -> _TopupCursor:
        data = job.resume if job is not None else None
        try:
            return cls.model_validate(data) if isinstance(data, dict) else cls()
        except ValueError:
            return cls()

    def add(self, view: BackfillTopupView) -> _TopupCursor:
        return _TopupCursor(
            units_done=self.units_done + view.units_done,
            units_failed=self.units_failed + view.units_failed,
            units_retry=view.units_retry,
            calls=self.calls + view.calls,
        )


def _units_left(state: Any, phases: list[str]) -> int:
    from stonks.ingest.backfill.state import BackfillState

    summary = BackfillState(state).summary()
    return sum(summary[p].remaining for p in phases if p in summary)


def _stop_asked(job: JobContext) -> bool:
    """A restart asked the job to park, or a cancel or the time limit ends it."""
    return job.park_requested or job.cancel_requested


def _close(source: Any) -> None:
    close = getattr(source, "close", None)
    if close is not None:
        close()


class BackfillTopupService:
    """Queues and runs the top-up as a ``lake_write`` job of the server."""

    def __init__(self, context: AppContext, runner: JobRunner | None = None) -> None:
        self._ctx = context
        self._runner = runner
        self._source_factory: Callable[[], DataSource] | None = None
        self._clock: Any = None
        if runner is not None:
            runner.register(
                BACKFILL_TOPUP_JOB, self._handle, lock=LAKE_WRITE_LANE, restart="checkpoint"
            )

    def use_source(self, factory: Callable[[], DataSource], *, clock: Any = None) -> None:
        """Tests: a fake vendor (and a fake clock with a ``sleep``)."""
        self._source_factory = factory
        self._clock = clock

    def submit(self, request: BackfillTopupRequest, *, owner_id: str | None = None) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise RuntimeError("BackfillTopupService has no job runner")
        check_request(self._ctx.settings, request)  # fail fast, before queueing
        return self._runner.submit(
            BACKFILL_TOPUP_JOB, request.model_dump(mode="json"), owner_id=owner_id
        )

    def submit_as(self, body: BackfillTopupStart, principal: Principal) -> Job:
        """Queue it for ``principal``, with one audit row. A person says why
        (REQ-QUAL-LIFT-2)."""
        from stonks.accounts.audit import AuditLog

        reason = person_reason(principal, body.reason)
        request = BackfillTopupRequest.model_validate(body.model_dump(exclude={"reason"}))
        job = self.submit(request, owner_id=principal.user_id)
        details = request.model_dump(mode="json", exclude_none=True)
        if reason:
            details["reason"] = reason
        with self._ctx.state() as state:
            AuditLog(state).record(
                principal.actor, "backfill.topup", "job", job.id, details=details
            )
        return job

    def run(
        self, request: BackfillTopupRequest, progress: JobContext | None = None
    ) -> BackfillTopupView:
        """Run the top-up. As a job it parks after the batch in hand when the
        app restarts. The backfill's own tables already say which units are
        done and which are left, so the cursor keeps the counts only and the
        next start goes on with the units left (REQ-OPS-CD-48)."""
        before = _TopupCursor.of(progress)
        left_calls = request.max_calls
        if left_calls is not None:
            left_calls = max(1, left_calls - before.calls)
        view = self._run(request.model_copy(update={"max_calls": left_calls}), progress)
        total = before.add(view)
        if view.stopped == "stopped":  # only a park stops it early
            with self._ctx.state() as state:
                total.units_left = _units_left(state, view.phases)
            raise JobParked(total.model_dump(mode="json"))
        return view.model_copy(update=total.model_dump(exclude={"units_left"}))

    def _run(self, request: BackfillTopupRequest, progress: JobContext | None) -> BackfillTopupView:
        settings = self._ctx.settings
        source = (
            self._source_factory() if self._source_factory is not None else default_source(settings)
        )
        clock = self._clock
        try:
            with (
                self._ctx.lake() as lake,
                self._ctx.state() as state,
                step("topup", "Refreshing", detail=", ".join(request.phases or []) or None),
            ):
                view = run_topup(
                    settings,
                    lake,
                    state,
                    request,
                    source=source,
                    clock=clock,
                    sleep=clock.sleep if clock is not None else None,
                    stop=None if progress is None else lambda: _stop_asked(progress),
                )
            if progress is not None:
                progress.check_cancelled()  # a cancel or the time limit, not a park
            return view
        finally:
            _close(source)

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> BackfillTopupView:
        return self.run(BackfillTopupRequest.model_validate(params), progress=ctx)
