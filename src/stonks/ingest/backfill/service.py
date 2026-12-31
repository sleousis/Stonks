"""Builds a backfill from settings and reports its progress: what the CLI
(``stonks ingest backfill``) calls."""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Collection
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.ingest.backfill.base import BackfillContext, BackfillPhase, PhasePreview
from stonks.ingest.backfill.budget import CallBudget
from stonks.ingest.backfill.registry import all_phases, select_phases
from stonks.ingest.backfill.runner import BackfillRunner, RunPulse, RunReport
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import BackfillState, DayCalls
from stonks.ingest.pipeline import IngestPipeline
from stonks.ingest.quality import BarQualityChecker
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.sources.base import DataSource, DataSourceError
from stonks.logging import get_logger
from stonks.store.duck import apply_limits, configure_limits
from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.ingest.backfill")

#: Plans that serve what the backfill asks for, per source id.
FULL_PLANS: dict[str, frozenset[str]] = {"eodhd": frozenset({"all_in_one"})}

_MEMORY = re.compile(r"^\d+(\.\d+)?\s*(KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.IGNORECASE)


class BackfillSetupError(ValueError):
    """The backfill cannot start (plan, schema)."""


def check_plan(source_id: str, plans: dict[str, str]) -> None:
    """Refuse to start on a plan that lacks full history, bulk or intraday:
    the shipped default is the free plan, so a paid install says so."""
    allowed = FULL_PLANS.get(source_id)
    if allowed is None:
        return
    plan = plans.get(source_id, "")
    if plan not in allowed:
        raise BackfillSetupError(
            f"the {source_id} plan is {plan or 'not set'!r}; the backfill needs "
            f"{' or '.join(sorted(allowed))}. Set [ensure.plans] {source_id} in your own "
            "config or STONKS_EODHD_PLAN=all_in_one"
        )


def limit_duckdb(lake: DuckDBLake, settings: BackfillSettings) -> None:
    """Cap DuckDB's memory and threads while the CLI backfill holds the
    lake. The CLI backfill owns its process, so its values become the
    process's DuckDB limits (store/duck.py, one owner per process): a lake
    opened later in the same process keeps them instead of the ``[lake]``
    value. The in-app backfill never calls this: there ``[lake]`` owns the
    app's shared lake database."""
    memory = settings.duckdb_memory_limit.strip()
    if not _MEMORY.match(memory):
        raise BackfillSetupError(f"duckdb_memory_limit {memory!r} is not a size like 1GB")
    configure_limits(memory_limit=memory, threads=int(settings.duckdb_threads))
    apply_limits(lake.con)


def low_disk_problem(settings: Any) -> str | None:
    """Why the lake's disk is too full for the backfill, ``None`` while it
    is not (REQ-DATA-BF-15). The floor is the health report's own
    (``[production.health] min_free_disk_pct`` and ``min_free_disk_gb``)."""
    from stonks.ops.disk import check_floor

    health = settings.production.health
    return check_floor(
        settings.lake.path, min_pct=health.min_free_disk_pct, min_gb=health.min_free_disk_gb
    ).problem


def low_disk_watch(base: Any) -> Callable[[], str | None]:
    """:func:`low_disk_problem` for a run that loaded its settings once (the
    standalone ``run``): every call reads the console overrides over
    ``base`` again, so a floor an admin changes counts at the next batch.
    While the state file cannot be read, the last settings read hold."""
    from stonks.config_overrides import with_overrides

    latest = base

    def ask() -> str | None:
        nonlocal latest
        try:
            latest = with_overrides(base)
        except Exception as exc:
            _log.warning("backfill.overrides_unreadable", error=str(exc))
        return low_disk_problem(latest)

    return ask


def make_pipeline_factory(
    lake: DuckDBLake,
    quality: DataQualityConfig,
    adjustment_tolerance: float,
    *,
    clock: Callable[[], datetime] | None = None,
    state_path: str | Path | None = None,
) -> Callable[[DataSource], IngestPipeline]:
    """Pipelines over replayed rows: the usual quality checks, no fallback
    source (it would refetch from another vendor) and no alerts (a run of
    days would send one per batch). Tickers that moved to another source for
    good (``state_path`` holds the moves) are left out: the daily price jobs
    store them."""
    from stonks.scheduling.calendar import TickerSessionCalendar

    checker = BarQualityChecker(quality, calendar=TickerSessionCalendar())

    def left_out(source_id: str) -> dict[str, Any]:
        from stonks.ingest.source_moves import moved_tickers

        assert state_path is not None
        return dict.fromkeys(moved_tickers(state_path, source_id))

    def make(source: DataSource) -> IngestPipeline:
        return IngestPipeline(
            source,
            lake,
            quality=checker,
            fallback=None,
            notifier=None,
            clock=clock,
            adjustment_tolerance=adjustment_tolerance,
            moved=None if state_path is None else left_out,
        )

    return make


def free_source_factory(cfg: Any) -> Callable[[str], DataSource]:
    """Builds the free sources the unmetered phases read from
    ``[sources.*]`` (``SourcesConfig``): ``edgar`` (raises until
    ``[sources.edgar] user_agent`` is set), ``ibkr_borrow`` and
    ``defillama``. None of them is metered against the EODHD budget."""

    def build(source_id: str) -> DataSource:
        if source_id == "edgar":
            from stonks.ingest.sources.edgar import EdgarDataSource

            edgar = EdgarDataSource.from_config(cfg.edgar)
            edgar.set_answer_guard(cfg.guard)
            return edgar
        if source_id == "ibkr_borrow":
            from stonks.ingest.sources.ibkr_borrow import IbkrBorrowDataSource

            borrow = IbkrBorrowDataSource.from_config(cfg.ibkr_borrow)
            borrow.set_answer_guard(cfg.guard)
            return borrow
        if source_id == "defillama":
            from stonks.ingest.sources.registry import build_source

            return build_source("defillama", cfg)
        raise DataSourceError(f"no free source {source_id!r} for the backfill")

    return build


def build_runner(
    *,
    source: DataSource,
    lake: DuckDBLake,
    state: BackfillState,
    settings: BackfillSettings,
    make_pipeline: Callable[[DataSource], IngestPipeline],
    phases: Collection[str] | None = None,
    exchanges: Collection[str] | None = None,
    max_calls: int | None = None,
    until_budget: bool = False,
    daily_budget: int | None = None,
    clock: Callable[[], datetime] | None = None,
    sleep: Callable[[float], None] | None = None,
    sources: Callable[[str], DataSource] | None = None,
    should_stop: Callable[[], bool] | None = None,
    write_gate: Callable[[], AbstractContextManager[object]] | None = None,
    heartbeat: Callable[[str], None] | None = None,
    give_way: Callable[[], bool] | None = None,
    low_disk: Callable[[], str | None] | None = None,
    pulse: RunPulse | None = None,
) -> tuple[BackfillRunner, CallBudget]:
    """A runner and its budget, with the budget metering ``source``.
    ``should_stop``, ``write_gate``, ``heartbeat``, ``give_way``,
    ``low_disk`` and ``pulse`` are the host's hooks (see
    :class:`BackfillRunner`)."""
    clock = clock or (lambda: datetime.now(UTC))
    sleep = sleep or time.sleep
    budget = CallBudget(
        daily_budget=daily_budget or settings.daily_budget,
        usage=source.fetch_usage,
        spent_today=lambda day: state.calls_on(day).calls,
        run_cap=max_calls,
        requests_per_minute=settings.requests_per_minute,
        usage_check_seconds=settings.usage_check_seconds,
        reset_margin=timedelta(minutes=settings.reset_margin_minutes),
        clock=clock,
        sleep=sleep,
    )
    source.set_request_meter(budget)
    ctx = BackfillContext(
        source=source,
        lake=lake,
        state=state,
        settings=settings,
        make_pipeline=make_pipeline,
        exchanges=frozenset(e.upper() for e in exchanges) if exchanges else None,
        clock=clock,
        sources=sources,
    )
    runner = BackfillRunner(
        ctx,
        select_phases(phases),
        budget,
        until_budget=until_budget,
        clock=clock,
        sleep=sleep,
        should_stop=should_stop,
        write_gate=write_gate,
        heartbeat=heartbeat,
        give_way=give_way,
        low_disk=low_disk,
        pulse=pulse,
    )
    return runner, budget


def phase_preview(lake: DuckDBLake, phase_id: str) -> PhasePreview:
    """What the on-request phase ``phase_id`` would do now."""
    [phase] = select_phases([phase_id])
    found = phase.preview(lake)
    if found is None:
        raise ValueError(
            f"{phase_id} has no preview: docs/backfill.md says how to check it first"
            if phase.on_request
            else f"{phase_id} is part of the whole backfill: its status says what is left"
        )
    return found


# ---- status --------------------------------------------------------------------------


@dataclass(frozen=True)
class PhaseStatus:
    phase: str
    title: str
    listed: bool
    done: int
    failed: int
    retry: int
    pending: int
    calls: int
    rows: int
    #: Calls the remaining units should take (``None``: not listed yet).
    calls_left: int | None
    #: When a unit of the phase was last fetched (``None``: never).
    fetched_at: datetime | None = None
    #: Units among the remaining ones that are waiting to be fetched again.
    refresh_left: int = 0
    #: Days after which the phase fetches a unit again (``None``: never).
    refresh_days: float | None = None

    @property
    def remaining(self) -> int:
        return self.pending + self.retry


@dataclass(frozen=True)
class BackfillStatus:
    phases: list[PhaseStatus]
    today: DayCalls
    daily_budget: int

    @property
    def calls_left(self) -> int:
        """Calls the whole fill still needs (every listed phase)."""
        return sum(p.calls_left or 0 for p in self.phases)

    @property
    def calls_used_today(self) -> int:
        """Today's calls: our own count, or the vendor's when it is higher."""
        return max(self.today.calls, self.today.vendor_used or 0)

    @property
    def calls_left_today(self) -> int:
        """Calls the daily budget still allows today (never below zero)."""
        return max(0, self.daily_budget - self.calls_used_today)

    @property
    def eta_days(self) -> float:
        return self.calls_left / self.daily_budget if self.daily_budget else float("inf")


def _average_cost(
    phase: BackfillPhase, done: int, calls: int, settings: BackfillSettings, now: datetime
) -> float:
    fresh = phase.eta_cost(settings, now.date())
    if done > 0 and calls > 0:
        # the calls of a unit fetched several times add up
        return calls / done if phase.refresh_after is None else min(calls / done, fresh)
    return fresh


def backfill_status(
    state: BackfillState,
    settings: BackfillSettings,
    *,
    phases: Collection[str] | None = None,
    today: datetime | None = None,
) -> BackfillStatus:
    """Per phase: units done, failed, waiting to retry and left, calls spent
    and the calls left at the average cost so far; today's calls; and the
    days left at the daily budget. A phase that runs on request only shows
    once someone started it. Reads the state only (no network)."""
    summary = state.summary()
    now = today or datetime.now(UTC)
    rows: list[PhaseStatus] = []
    # a phase that runs on request only shows once someone asked for it
    shown = (
        select_phases(phases)
        if phases
        else [p for p in all_phases() if not p.on_request or p.phase_id in summary]
    )
    for phase in shown:
        s = summary.get(phase.phase_id)
        every = phase.refresh_interval(settings)
        if s is None or s.listed_at is None:
            rows.append(PhaseStatus(phase.phase_id, phase.title, False, 0, 0, 0, 0, 0, 0, None))
            continue
        per_unit = _average_cost(phase, s.done, s.done_calls, settings, now)
        rows.append(
            PhaseStatus(
                phase=phase.phase_id,
                title=phase.title,
                listed=True,
                done=s.done,
                failed=s.failed,
                retry=s.retry,
                pending=s.pending,
                calls=s.calls,
                rows=s.rows,
                calls_left=round(per_unit * s.remaining),
                fetched_at=s.fetched_at,
                refresh_left=s.refresh_left,
                refresh_days=every.total_seconds() / 86_400 if every is not None else None,
            )
        )
    return BackfillStatus(
        phases=rows, today=state.calls_on(now.date()), daily_budget=settings.daily_budget
    )


__all__ = [
    "BackfillSetupError",
    "BackfillStatus",
    "PhaseStatus",
    "RunReport",
    "backfill_status",
    "build_runner",
    "check_plan",
    "free_source_factory",
    "limit_duckdb",
    "low_disk_problem",
    "low_disk_watch",
    "make_pipeline_factory",
    "phase_preview",
]
