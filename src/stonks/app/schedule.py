"""ScheduleService: the scheduler as the API sees it (roadmap 12.2-12.3).

- Hosts the in-process scheduler when ``[scheduler].backend`` resolves to
  ``in_process`` (:meth:`start_hosted` / :meth:`stop_hosted`, called by the
  API lifespan).
- Lists jobs with their next fire and the recent scheduled runs.
- Runs a job now (a ``manual:`` run key, audited), on a background thread
  through the API's own job runner, like the hosted scheduler does.
- Renders Prometheus metrics and the readiness / liveness probes.

Transport-neutral: probes come back as :class:`ProbeView` and metrics as
text; the API decides status codes and auth.
"""

from __future__ import annotations

import json
import os
import threading
from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.accounts import AuditLog, Scope
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcDatetime
from stonks.logging import get_logger
from stonks.scheduling import delivery
from stonks.scheduling.calendar import US_CALENDAR, get_calendar
from stonks.scheduling.config import (
    LIVE_ORDER_ACTIONS,
    SchedulerConfig,
    resolve_backend,
    scheduler_config_from,
)
from stonks.scheduling.in_process import (
    IN_PROCESS_ACTIONS,
    InProcessExecutor,
    SchedulerHandle,
    start_in_process_scheduler,
)
from stonks.scheduling.jobs import JobSpec, build_job_specs
from stonks.scheduling.metrics import (
    MetricFamily,
    Sample,
    latest_daily_bars,
    liveness,
    metrics_text,
    readiness,
    render_prometheus,
    scheduler_liveness,
)
from stonks.scheduling.runs import (
    MANUAL_PREFIX,
    RunRecord,
    RunStore,
    already_running_message,
)
from stonks.scheduling.triggers import Fire

_log = get_logger("stonks.app.schedule")

RECENT_RUNS_MAX = 200


#: What an admin types to run a job that touches real-money orders now
#: (owner decision OPS8, REQ-OPS-SCHED-21).
RUN_LIVE_PHRASE = "RUN LIVE JOB"


class LivePortfolioRef(BaseModel):
    id: str
    name: str


class RunNowRequest(BaseModel):
    #: The date the run is for; default today (UTC).
    as_of: date | None = None
    #: Why it runs outside the schedule, kept in the audit log.
    reason: Reason
    #: Exactly ``RUN LIVE JOB`` when the job touches real money
    #: (``live_portfolios`` on the job is not empty).
    confirmation: str | None = Field(default=None, max_length=64)


class RunNowView(BaseModel):
    job: str
    run_key: str
    as_of: date
    #: Always ``started``: the run continues in the background; watch
    #: ``GET /api/schedule`` for its status.
    status: str = "started"


#: Why a job has nothing to do on this install: intraday trading or real-time
#: prices are off, no portfolio trades during the day, the app checks price
#: alerts itself as prices come in, live options are off,
#: no IB Gateway is set up, no portfolio trades at a broker, no broker
#: connection exists, no strategy learns from data, or off-machine backup is
#: not set up. The job still fires and skips. The console groups it apart and
#: offers no Run now.
JobOffReason = Literal[
    "engine_off",
    "live_prices_off",
    "no_intraday_portfolio",
    "checked_in_app",
    "options_off",
    "no_gateway",
    "no_live_portfolio",
    "no_connections",
    "no_learning_strategies",
    "no_option_strategies",
    "offsite_off",
]

#: Jobs that trade: a restart never falls inside one or just before one
#: (docs/design/auto-deploy.md section 12.5).
TRADING_ACTIONS = frozenset(
    {
        "tick",
        "live_submit",
        "live_stops",
        "algo_slices",
        "options_live",
        "options_strategies",
        "engine_start",
    }
)

#: Jobs that need ``[backup.offsite]`` on. The restore drill is not one:
#: without a bucket it restores the newest local backup (REQ-OPS-BAK-12).
_OFFSITE_ACTIONS = frozenset({"offsite_backup"})

#: Jobs that act only on portfolios at a broker or past the simulated stage.
_LIVE_ACTIONS = frozenset(
    {
        "live_reconcile",
        "live_submit",
        "live_stops",
        "stop_watch",
        "live_gate_days",
        "live_margin",
        "algo_slices",
        "halt_cancels",
        "options_live",
    }
)


class ScheduledJobView(BaseModel):
    name: str
    action: str
    #: Short form, as the CLI prints it (``XNYS close + 45 min on trading days``).
    trigger: str
    #: When it runs in plain English, for people.
    trigger_text: str = ""
    next_run_at: UtcDatetime | None
    next_as_of: date | None
    off_reason: JobOffReason | None = None
    #: The portfolios trading real money a run of this job can send orders
    #: for. Not empty: Run now needs a reason and the typed ``RUN LIVE JOB``.
    live_portfolios: list[LivePortfolioRef] = Field(default_factory=list)


#: Who started a run: a trigger, Run now, or someone outside the scheduler
#: (a trading run from the console's Orders page, the API or the CLI).
RunOrigin = Literal["schedule", "run_now", "outside"]


#: The key a job keeps a raw error under, at any depth of its detail.
RAW_ERROR_KEY = "error_detail"


def _without_raw_errors(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _without_raw_errors(v) for k, v in value.items() if k != RAW_ERROR_KEY}
    if isinstance(value, list):
        return [_without_raw_errors(v) for v in value]
    return value


#: Who started a run: the scheduler, an admin's Run now, or someone outside
#: the scheduler (a trading run from Orders, the API or the CLI).
RunActor = Literal["scheduler", "admin", "outside"]

#: How many runs of one job its history shows (REQ-OPS-SCHED-23).
JOB_RUNS_DEFAULT = 30
JOB_RUNS_MAX = 100


class ScheduledRunView(BaseModel):
    id: str
    job_name: str
    action: str
    run_key: str
    scheduled_for: UtcDatetime
    as_of: str | None
    #: ``running``, ``succeeded``, ``skipped`` or ``failed``; a trading run
    #: from outside the scheduler can also be ``partial``.
    status: str
    catch_up: bool
    started_at: UtcDatetime
    finished_at: UtcDatetime | None
    detail: dict[str, Any] | None
    #: The plain sentence of a failed run, for everyone.
    error: str | None
    origin: RunOrigin = "schedule"
    #: Seconds from start to end (null while it runs).
    duration_seconds: float | None = None
    actor: RunActor = "scheduler"
    #: The admin who pressed Run now. Admins only.
    actor_name: str | None = None
    #: The raw error behind ``error``. Admins only.
    error_detail: str | None = None

    @classmethod
    def of(cls, r: RunRecord, *, admin: bool = False) -> ScheduledRunView:
        """``admin`` keeps the raw errors a job left in its detail."""
        fields = {f: getattr(r, f) for f in _RECORD_FIELDS}
        raw = (r.detail or {}).get(RAW_ERROR_KEY) if isinstance(r.detail, dict) else None
        if not admin:
            fields["detail"] = _without_raw_errors(fields["detail"])
        manual = r.run_key.startswith(MANUAL_PREFIX)
        origin: RunOrigin = "run_now" if manual else "schedule"
        duration = (
            max(0.0, (r.finished_at - r.started_at).total_seconds()) if r.finished_at else None
        )
        return cls(
            **fields,
            origin=origin,
            duration_seconds=duration,
            actor="admin" if manual else "scheduler",
            error_detail=str(raw) if admin and raw else None,
        )


_RECORD_FIELDS = tuple(
    f
    for f in ScheduledRunView.model_fields
    if f not in ("origin", "duration_seconds", "actor", "actor_name", "error_detail")
)


class JobRunsView(BaseModel):
    """One job's last runs, newest first (REQ-OPS-SCHED-23)."""

    job: str
    action: str
    runs: list[ScheduledRunView]


def people_words(state: Any, views: list[ScheduledRunView], *, admin: bool) -> None:
    """Fill in who started each Run now and, for a run that waited on an
    app job, that job's plain error sentence. Admins also get the raw error
    (``error_detail``) and the admin's name. Changes ``views`` in place."""
    job_ids = sorted(
        {
            str(v.detail["job_id"])
            for v in views
            if v.status == "failed" and isinstance(v.detail, dict) and v.detail.get("job_id")
        }
    )
    if job_ids:
        marks = ", ".join("?" * len(job_ids))
        rows = state.sql(f"SELECT id, error, error_detail FROM jobs WHERE id IN ({marks})", job_ids)
        errors = {r["id"]: (r["error"], r["error_detail"]) for r in rows}
        for v in views:
            job_id = v.detail.get("job_id") if isinstance(v.detail, dict) else None
            if v.status != "failed" or job_id not in errors:
                continue
            plain, raw = errors[job_id]
            if admin:
                v.error_detail = raw or v.error_detail or (v.error if v.error != plain else None)
            if plain:
                v.error = plain
    manual = sorted({v.run_key for v in views if v.origin == "run_now"})
    if not manual:
        return
    marks = ", ".join("?" * len(manual))
    rows = state.sql(
        "SELECT a.actor, json_extract(a.details_json, '$.run_key') AS run_key,"
        " u.display_name FROM audit_log a"
        " LEFT JOIN users u ON a.actor = 'user:' || u.id"
        " WHERE a.action = 'schedule.run_now'"
        f" AND json_extract(a.details_json, '$.run_key') IN ({marks})",
        manual,
    )
    names = {r["run_key"]: r["display_name"] or r["actor"] for r in rows}
    for v in views:
        if admin and v.run_key in names:
            v.actor_name = str(names[v.run_key])


#: ``tick_runs.status`` in the scheduled runs' words.
_TICK_RUN_STATUS: dict[str, str] = {"ok": "succeeded", "partial": "partial", "error": "failed"}


def _utc_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def outside_trading_runs(state: Any, *, job_name: str, limit: int) -> list[ScheduledRunView]:
    """Trading runs no scheduled run started (the console, the API, the
    CLI), newest first, as schedule rows. Only the status, the day and the
    tick id: order and fill counts stay on the Trading runs page, which
    scopes them to the reader's portfolios."""
    from stonks.app.ticks import _AS_OF_SQL, _as_of

    rows = state.sql(
        f"SELECT t.*, {_AS_OF_SQL} FROM tick_runs t WHERE t.id NOT IN ("
        " SELECT json_extract(detail_json, '$.tick_id') FROM scheduled_runs"
        " WHERE action = 'tick' AND json_extract(detail_json, '$.tick_id') IS NOT NULL)"
        " AND NOT (t.status = 'running' AND EXISTS ("
        "  SELECT 1 FROM scheduled_runs WHERE action = 'tick' AND status = 'running'))"
        " ORDER BY t.started_at DESC, t.rowid DESC LIMIT ?",
        [limit],
    )
    views = []
    for row in rows:
        summary = json.loads(row["summary_json"]) if row["summary_json"] else {}
        started = _utc_datetime(row["started_at"])
        as_of = _as_of(row)
        detail: dict[str, Any] = {"tick_id": row["id"]}
        if "dry_run" in summary:
            detail["dry_run"] = bool(summary["dry_run"])
        views.append(
            ScheduledRunView(
                id=row["id"],
                job_name=job_name,
                action="tick",
                run_key=f"outside:{row['id']}",
                scheduled_for=started,
                as_of=as_of.isoformat() if as_of else None,
                status=_TICK_RUN_STATUS.get(row["status"]) or str(row["status"]),
                catch_up=False,
                started_at=started,
                finished_at=_utc_datetime(row["finished_at"]) if row["finished_at"] else None,
                detail=detail,
                error=summary.get("error"),
                origin="outside",
                actor="outside",
                duration_seconds=(
                    max(0.0, (_utc_datetime(row["finished_at"]) - started).total_seconds())
                    if row["finished_at"]
                    else None
                ),
            )
        )
    return views


#: The console's "market opens soon" window starts this long before the open.
PRE_OPEN_MINUTES = 30


class SessionTimesView(BaseModel):
    #: The session's local trading date.
    date: date
    #: ``PRE_OPEN_MINUTES`` before the open (UTC).
    pre_open: UtcDatetime
    open: UtcDatetime
    close: UtcDatetime


class MarketSessionsView(BaseModel):
    #: The exchange calendar the scheduler's session triggers follow.
    calendar: str
    is_open: bool
    #: Today's session, or null when the market does not trade today.
    today: SessionTimesView | None
    #: The first session after today.
    next: SessionTimesView
    #: The exchange's IANA time zone, for the console's "exchange time"
    #: tooltip next to times shown in the person's own zone (REQ-UX-DS-7).
    time_zone: str = "UTC"


class MissedRunView(BaseModel):
    """A scheduled trading run that did not finish within
    :data:`MISSED_RUN_GRACE` of its due time (REQ-PORT-TICK-19)."""

    job: str
    due_at: UtcDatetime
    as_of: date
    #: ``did not run``, ``still running``, ``failed`` or another run status.
    reason: str


#: How soon after its due time a trading run that has not finished shows
#: as missed on Today (REQ-PORT-TICK-19). A job's own shorter deadline wins.
MISSED_RUN_GRACE = timedelta(minutes=15)


class ScheduleView(BaseModel):
    #: The backend ``[scheduler].backend`` resolves to.
    backend: str
    #: True while this API process hosts the scheduler loop (its thread is alive).
    hosted: bool
    #: A scheduler (here or on its own) heartbeated lately or is running a
    #: job. Null when the heartbeat could not be read (unknown).
    running: bool | None = False
    jobs: list[ScheduledJobView]
    recent: list[ScheduledRunView]
    #: Market session times from the calendar (null if it cannot be read).
    market: MarketSessionsView | None = None
    #: The newest trading run that has not finished 15 minutes after it was
    #: due, with the reason when known (null when none is missed).
    missed_trading_run: MissedRunView | None = None


class ProbeView(BaseModel):
    status: str
    #: Check name -> ``ok`` or ``fail`` (details are logged, not served).
    checks: dict[str, str] = Field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == "ok"

    def failing(self) -> list[str]:
        return [k for k, v in self.checks.items() if v != "ok"]


def _probe(ok: bool, checks: dict[str, str], name: str) -> ProbeView:
    view = ProbeView(
        status="ok" if ok else "fail",
        checks={k: "ok" if v == "ok" else "fail" for k, v in checks.items()},
    )
    if not ok:
        _log.warning(f"probe.{name}_failed", checks=checks)
    return view


class ScheduleService:
    def __init__(
        self,
        context: AppContext,
        *,
        config: SchedulerConfig | None = None,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        """``config`` defaults to ``settings.scheduler`` (once that field
        exists), else ``[scheduler]`` of the TOML config."""
        self._ctx = context
        self._config = config
        self._clock = clock or (lambda: datetime.now(UTC))
        self._services: Any = None
        self._inflight: set[str] = set()
        #: The schedulers of the Run now runs at work (a restart waits for them).
        self._manual: list[Any] = []
        self._guard = threading.Lock()
        self.handle: SchedulerHandle | None = None
        #: Serve's own notification delivery worker (``None``: not running).
        self.delivery: delivery.DeliveryHandle | None = None

    def bind(self, services: Any) -> None:
        """The ``Services`` container jobs run through (set once at wiring)."""
        self._services = services

    @property
    def config(self) -> SchedulerConfig:
        if self._config is None:
            self._config = scheduler_config_from(self._ctx.settings)
        return self._config

    def _store(self) -> RunStore:
        return RunStore(self._ctx.settings.state.path)

    def _specs(self, *, runnable: bool = False) -> list[JobSpec]:
        actions = IN_PROCESS_ACTIONS.names() if runnable else None
        try:
            return build_job_specs(self.config, actions=actions)
        except ValueError as exc:  # unknown action or calendar in [scheduler]
            raise ValidationError(f"[scheduler] config: {exc}") from None

    def next_trading_fire(self, now: datetime | None = None) -> tuple[str, datetime] | None:
        """The next fire of a trading job this install really runs (a tick,
        a submit window, stops, algo slices, the engine): ``(job name, when)``
        or ``None``. A restart never falls inside one (REQ-OPS-CD-50).
        ``algo_slices`` fires every few minutes day and night, so it counts
        only while a parent order is being worked."""
        now = now or self._clock()
        specs = [s for s in self._specs() if s.action in TRADING_ACTIONS]
        if not specs or not self.config.enabled:
            return None
        if not self._slices_waiting():
            specs = [s for s in specs if s.action != "algo_slices"]
        facts = self._install_facts({s.action for s in specs})
        best: tuple[str, datetime] | None = None
        for spec in specs:
            if self._off_reason(spec.action, facts, spec.params) is not None:
                continue
            fire = spec.trigger.next_fire(now)
            if fire is None:
                continue
            if best is None or fire.scheduled_for < best[1]:
                best = (spec.name, fire.scheduled_for)
        return best

    def _slices_waiting(self) -> bool:
        """Whether a TWAP or VWAP parent order is still being worked. A read
        that fails counts as one, so it never lets a restart through."""
        from stonks.production import algo_slices

        try:
            with self._ctx.state() as state:
                return algo_slices.open_parent_count(state) > 0
        except Exception as exc:
            _log.warning("schedule.open_parents_unreadable", error_type=type(exc).__name__)
            return True

    def trading_run_now(self) -> str | None:
        """The trading job the hosted scheduler runs right now, if any. Each
        lane is checked on its own: a maintenance job on the general lane
        never hides a trading job on the trading lane."""
        handle = self.handle
        scheduler = getattr(handle, "scheduler", None)
        running = getattr(scheduler, "running_jobs", None)
        if not running:
            return None
        actions = {s.name: s.action for s in getattr(scheduler, "specs", [])}
        return next((name for name in running if actions.get(name) in TRADING_ACTIONS), None)

    def schedulers(self) -> list[Any]:
        """The hosted scheduler and those of the Run now runs at work: what a
        restart waits for. Empty when another process hosts the scheduler,
        since nobody here would start a paused run again."""
        hosted = getattr(self.handle, "scheduler", None)
        if hosted is None:
            return []
        with self._guard:
            return [hosted, *self._manual]

    # ---- hosting ------------------------------------------------------------------

    def start_hosted(self) -> SchedulerHandle | None:
        """Start the in-process scheduler when the backend resolves to
        ``in_process`` (None otherwise, or when another holds the lock),
        then serve's own delivery worker (``[notify] deliver_in_serve``:
        in ``auto`` a standby worker that sends only while no scheduler
        holds the lock)."""
        backend = resolve_backend(self.config, os.environ)
        if self.handle is None and backend == "in_process":
            self.handle = start_in_process_scheduler(
                self._services, self._ctx.settings, config=self.config
            )
            if self.handle is not None:
                _log.info("scheduler.hosted")
        if self.handle is None and backend == "local":
            self._warn_if_no_scheduler()
        if self.delivery is None:
            self.delivery = delivery.start_serve_delivery_worker(
                self._ctx.settings,
                self.config,
                hosted_scheduler=self.handle is not None,
                hosted_delivery=self.handle is not None and self.handle.delivery is not None,
            )
        return self.handle

    def _warn_if_no_scheduler(self) -> None:
        """Serve hosts no scheduler and expects a separate ``local`` one:
        say so when none has a fresh heartbeat. On 2026-12-06 the Local PC
        install had run without any scheduler since v1.0, silently."""
        try:
            alive = self._scheduler_running(self._store(), [], self._clock())
        except Exception:
            alive = None
        if alive:
            return
        _log.warning(
            "scheduler.none",
            backend="local",
            hint="no scheduler runs scheduled jobs; set STONKS_SCHEDULER_BACKEND=in_process "
            "to run it inside stonks serve, or start `python -m stonks.scheduling run`",
        )

    def hosting(self) -> bool:
        """Whether this process's scheduler thread is alive right now."""
        handle = self.handle
        thread = getattr(handle, "thread", None)
        return handle is not None and thread is not None and thread.is_alive()

    def stop_hosted(self, timeout: float = 30.0) -> None:
        worker, self.delivery = self.delivery, None
        if worker is not None:
            worker.stop(timeout=timeout)
        handle, self.handle = self.handle, None
        if handle is not None:
            handle.stop(timeout=timeout)
            _log.info("scheduler.hosted_stopped")

    # ---- reads ----------------------------------------------------------------------

    def runs_here(self, action: str) -> bool:
        """Whether a job with ``action`` is scheduled here and not off, the
        same answer as :meth:`overview` without working out any fire time
        (the status board polls this, P49)."""
        specs = [s for s in self._specs() if s.action == action]
        if not specs:
            return False
        facts = self._install_facts({action})
        return self._off_reason(action, facts) is None

    def overview(self, *, limit: int = 50, admin: bool = False) -> ScheduleView:
        """Every scheduled job and its recent runs. ``admin`` keeps raw errors."""
        now = self._clock()
        jobs = []
        specs = self._specs()
        facts = self._install_facts({s.action for s in specs})
        live = self._live_portfolios() if any(s.action in LIVE_ORDER_ACTIONS for s in specs) else []
        for spec in specs:
            fire = spec.trigger.next_fire(now)
            jobs.append(
                ScheduledJobView(
                    name=spec.name,
                    action=spec.action,
                    trigger=spec.trigger.describe(),
                    trigger_text=spec.trigger.plain(),
                    next_run_at=fire.scheduled_for if fire else None,
                    next_as_of=fire.as_of if fire else None,
                    off_reason=self._off_reason(spec.action, facts, spec.params),
                    live_portfolios=live if spec.action in LIVE_ORDER_ACTIONS else [],
                )
            )
        limit = min(limit, RECENT_RUNS_MAX)
        store = self._store()
        recent = [ScheduledRunView.of(r, admin=admin) for r in store.recent(limit=limit)]
        recent = sorted(
            recent + self._outside_runs(jobs, limit), key=lambda r: r.started_at, reverse=True
        )[:limit]
        self._people_words(recent, admin=admin)
        return ScheduleView(
            backend=resolve_backend(self.config, os.environ),
            hosted=self.hosting(),
            running=self._scheduler_running(store, recent, now),
            jobs=jobs,
            recent=recent,
            market=self.market_sessions(now),
            missed_trading_run=self._missed_trading_run(specs, jobs, store, now),
        )

    def job_runs(
        self, job: str, *, limit: int = JOB_RUNS_DEFAULT, admin: bool = False
    ) -> JobRunsView:
        """The last ``limit`` runs of ``job`` with their state, start,
        duration, who started them and the plain error; admins also get
        the raw error (REQ-OPS-SCHED-23)."""
        spec = next((s for s in self._specs() if s.name == job), None)
        if spec is None:
            raise NotFoundError(f"no scheduled job {job!r}")
        limit = max(1, min(limit, JOB_RUNS_MAX))
        runs = [
            ScheduledRunView.of(r, admin=admin)
            for r in self._store().recent(job_name=job, limit=limit)
        ]
        if spec.action == "tick":
            outside = self._outside_runs([], limit)
            runs = [
                *runs,
                *(r.model_copy(update={"job_name": job}) for r in outside),
            ]
            runs = sorted(runs, key=lambda r: r.started_at, reverse=True)[:limit]
        self._people_words(runs, admin=admin)
        return JobRunsView(job=job, action=spec.action, runs=runs)

    def _people_words(self, views: list[ScheduledRunView], *, admin: bool) -> None:
        try:
            with self._ctx.state() as state:
                people_words(state, views, admin=admin)
        except Exception as exc:  # the runs still show, with what they hold
            _log.warning("schedule.people_words_failed", error_type=type(exc).__name__)

    def _missed_trading_run(
        self, specs: list[JobSpec], jobs: list[ScheduledJobView], store: RunStore, now: datetime
    ) -> MissedRunView | None:
        """The newest trading run due more than 15 minutes ago without a
        finished run. A job that is off here never counts, and a read that
        fails shows nothing rather than a false alarm."""
        from dataclasses import replace

        from stonks.scheduling.deadman import missed_deadlines

        off = {j.name for j in jobs if j.off_reason}
        ticks = [
            replace(s, deadline=min(s.deadline or MISSED_RUN_GRACE, MISSED_RUN_GRACE))
            for s in specs
            if s.action == "tick" and s.name not in off
        ]
        if not ticks:
            return None
        try:
            first = store.first_started_at()
            if first is None:  # no scheduler ever ran: the stopped notice says so
                return None
            latest = store.latest_instance()
            misses = missed_deadlines(
                ticks,
                store,
                now,
                not_before=first,
                new_jobs_since=latest["started_at"] if latest else None,
            )
        except Exception as exc:
            _log.warning("schedule.missed_run_failed", error_type=type(exc).__name__)
            return None
        if not misses:
            return None
        miss = max(misses, key=lambda m: m.fire.scheduled_for)
        return MissedRunView(
            job=miss.job_name,
            due_at=miss.fire.scheduled_for,
            as_of=miss.fire.as_of,
            reason=miss.reason,
        )

    def _live_portfolios(self) -> list[LivePortfolioRef]:
        """The active portfolios that trade real money. A read that fails
        counts as one unknown live book, so the typed phrase is never
        skipped by an error."""
        from stonks.production.live.real_money import real_money_portfolios

        try:
            with self._ctx.state() as state:
                ids = real_money_portfolios(state, self._ctx.settings)
                if not ids:
                    return []
                marks = ", ".join("?" * len(ids))
                rows = state.sql(f"SELECT id, name FROM portfolios WHERE id IN ({marks})", ids)
                names = {r["id"]: r["name"] for r in rows}
                return [LivePortfolioRef(id=i, name=names.get(i) or i) for i in ids]
        except Exception as exc:
            _log.warning("schedule.live_portfolios_failed", error_type=type(exc).__name__)
            return [LivePortfolioRef(id="unknown", name="a portfolio that could not be read")]

    def _install_facts(self, actions: set[str]) -> dict[str, bool]:
        """What this install has, read only for the jobs that need it: a
        live portfolio, a broker connection, a strategy that learns. A read
        that fails counts as present, so a job is never hidden by an error."""
        facts: dict[str, bool] = {}
        try:
            with self._ctx.state() as state:
                if actions & _LIVE_ACTIONS:
                    facts["live_portfolio"] = bool(
                        state.sql(
                            "SELECT 1 FROM portfolios WHERE status != 'archived'"
                            " AND (kind = 'broker' OR live_stage != 'sim_paper') LIMIT 1"
                        )
                    )
                if "connections_sync" in actions:
                    facts["connections"] = bool(
                        state.sql("SELECT 1 FROM broker_connections LIMIT 1")
                    )
                if "model_retrain" in actions:
                    facts["learning"] = self._has_learning_strategy(state)
                if "options_strategies" in actions:
                    from stonks.options.live.strategies import day_runs

                    facts["option_strategies"] = bool(day_runs(state))
        except Exception as exc:
            _log.warning("schedule.install_facts_failed", error_type=type(exc).__name__)
        return facts

    def _has_learning_strategy(self, state: Any) -> bool:
        from stonks.lifecycle.retrain import is_retrainable
        from stonks.strategies._wrapping import import_strategy_class

        statuses = set(self._ctx.settings.lifecycle.statuses)
        for handle in self._ctx.registry_on(state).list_all():
            if handle.status not in statuses:
                continue
            try:
                probe = import_strategy_class(handle.class_path)(dict(handle.params))
            except Exception:
                return True  # cannot tell: keep the job in the main list
            if is_retrainable(probe):
                return True
        return False

    def _off_reason(
        self, action: str, facts: dict[str, bool], params: Mapping[str, Any] | None = None
    ) -> JobOffReason | None:
        settings = self._ctx.settings
        if action in ("engine_start", "engine_stop"):
            if not settings.engine.enabled:
                return "engine_off"
            if not settings.streaming.enabled:
                return "live_prices_off"
            if not settings.engine.books:
                return "no_intraday_portfolio"
        if action == "stream_final" and not settings.streaming.enabled:
            return "live_prices_off"
        if action == "price_alerts" and (params or {}).get("intraday"):
            if not settings.streaming.enabled:
                return "live_prices_off"
            if settings.streaming.run_in_app:
                return "checked_in_app"
        if action == "options_live" and not facts.get("live_portfolio", True):
            return "no_live_portfolio" if settings.production.options.live else "options_off"
        if (
            action in ("broker_health", "ibkr_reauth_reminder", "ingest_borrow")
            and not settings.brokers.ibkr.gateways
        ):
            return "no_gateway"
        if action in _LIVE_ACTIONS and not facts.get("live_portfolio", True):
            return "no_live_portfolio"
        if action == "connections_sync" and not facts.get("connections", True):
            return "no_connections"
        if action == "model_retrain" and not facts.get("learning", True):
            return "no_learning_strategies"
        if action == "options_strategies" and not facts.get("option_strategies", True):
            return "no_option_strategies"
        if action in _OFFSITE_ACTIONS and not settings.backup.offsite.enabled:
            return "offsite_off"
        return None

    def _outside_runs(self, jobs: list[ScheduledJobView], limit: int) -> list[ScheduledRunView]:
        """Trading runs started outside the scheduler, named after the
        trading run job so its Last run counts them too."""
        job_name = next((j.name for j in jobs if j.action == "tick"), "tick")
        try:
            with self._ctx.state() as state:
                return outside_trading_runs(state, job_name=job_name, limit=limit)
        except Exception as exc:  # the schedule still renders without them
            _log.warning("schedule.outside_runs_failed", error_type=type(exc).__name__)
            return []

    def _scheduler_running(
        self, store: RunStore, recent: list[ScheduledRunView], now: datetime
    ) -> bool | None:
        """A fresh heartbeat, or a scheduled run in progress (the heartbeat
        is written between jobs, so a long trading run is not a silence).
        A Run now runs on serve's own thread, so it never counts. None
        when the heartbeat could not be read (a slow or locked state
        database): unknown, never "stopped"."""
        if any(r.status == "running" and r.origin == "schedule" for r in recent):
            return True
        silence = max(timedelta(minutes=5), timedelta(seconds=3 * self.config.watchdog_seconds))
        try:
            return scheduler_liveness(store, now=now, max_silence=silence).ok
        except Exception as exc:
            _log.warning("schedule.liveness_failed", error_type=type(exc).__name__)
            return None

    def market_sessions(self, now: datetime | None = None) -> MarketSessionsView | None:
        """Pre-open, open and close for today and the next session, from
        the calendar of the first session trigger (``XNYS`` by default)."""
        now = now or self._clock()
        name = next(
            (
                cal
                for job in self.config.jobs
                if (cal := getattr(job.trigger, "calendar", None)) and job.trigger.type == "session"
            ),
            US_CALENDAR,
        )
        try:
            calendar = get_calendar(name)
            day = now.astimezone(UTC).date()
            today = calendar.session(day)
            upcoming = calendar.next_session(day)
        except Exception as exc:  # outside the calendar's range, unknown name
            _log.warning("schedule.market_sessions_failed", calendar=name, error=str(exc))
            return None

        def times(s: Any) -> SessionTimesView:
            return SessionTimesView(
                date=s.date,
                pre_open=s.open - timedelta(minutes=PRE_OPEN_MINUTES),
                open=s.open,
                close=s.close,
            )

        return MarketSessionsView(
            calendar=name,
            is_open=today is not None and today.open <= now < today.close,
            today=times(today) if today is not None else None,
            next=times(upcoming),
            time_zone=calendar.time_zone,
        )

    # ---- run now ---------------------------------------------------------------------

    def run_now(self, scope: Scope, job: str, request: RunNowRequest) -> RunNowView:
        """Start ``job`` now on a background thread (the tick and ingest
        wait for their lanes in the job runner). Audited; refused while the
        job has a running row (REQ-OPS-SCHED-22)."""
        spec = next((s for s in self._specs(runnable=True) if s.name == job), None)
        if spec is None:
            raise NotFoundError(f"no scheduled job {job!r}")
        live = self._live_portfolios() if spec.action in LIVE_ORDER_ACTIONS else []
        if live:
            names = ", ".join(f"{p.name} ({p.id})" for p in live)
            if (request.confirmation or "").strip() != RUN_LIVE_PHRASE:
                raise ValidationError(
                    f"{job} sends real-money orders for {names}: type {RUN_LIVE_PHRASE!r}"
                )
        now = self._clock()
        as_of = request.as_of or now.date()
        fire = Fire(now, as_of, f"{MANUAL_PREFIX}{now.isoformat()}")
        with self._guard:
            if job in self._inflight:
                raise ConflictError(f"a manual run of {job!r} is already in progress")
            self._inflight.add(job)
        try:
            # REQ-OPS-SCHED-22: never a second run beside a running one
            # (the scheduler's, another process's, or a manual one).
            current = self._store().running(job, now=now)
            if current is not None:
                raise ConflictError(already_running_message(current))
            with self._ctx.state() as state:
                AuditLog(state).record(
                    scope.actor,
                    "schedule.run_now",
                    "scheduled_job",
                    job,
                    details={
                        "as_of": as_of.isoformat(),
                        "run_key": fire.key,
                        "reason": request.reason,
                        **({"live_portfolios": [p.id for p in live]} if live else {}),
                    },
                )
            thread = threading.Thread(
                target=self._run_manual,
                args=(spec, fire),
                name=f"stonks-run-now-{job}",
                daemon=True,
            )
            thread.start()
        except BaseException:
            self._release(job)
            raise
        _log.info("schedule.run_now", job=job, run_key=fire.key, actor=scope.actor)
        return RunNowView(job=job, run_key=fire.key, as_of=as_of)

    def _run_manual(self, spec: JobSpec, fire: Fire) -> None:
        from stonks.notify import notifier_from_settings
        from stonks.scheduling.scheduler import Scheduler

        hosted = getattr(self.handle, "scheduler", None)
        scheduler: Scheduler | None = None
        try:
            store = self._store()
            store.migrate()
            scheduler = Scheduler(
                [spec],
                store,
                settings=self._ctx.settings,
                notifier=notifier_from_settings(self._ctx.settings),
                config=self.config,
                executor=InProcessExecutor(
                    self._services,
                    timeout_seconds=self.config.job_timeout_minutes * 60,
                    reruns=hosted is not None,
                ),
            )
            with self._guard:
                self._manual.append(scheduler)
            if hosted is not None and hosted.held:
                scheduler.hold()
            scheduler.run_one(spec, fire)
            if hosted is not None:
                # It gave way to a restart: the hosted scheduler goes on.
                for paused in scheduler.paused:
                    hosted.adopt(paused)
        except Exception as exc:  # run_one records job failures; this is wiring
            _log.error("schedule.run_now_failed", job=spec.name, error_type=type(exc).__name__)
        finally:
            with self._guard:
                if scheduler in self._manual:
                    self._manual.remove(scheduler)
            self._release(spec.name)

    def _release(self, job: str) -> None:
        with self._guard:
            self._inflight.discard(job)

    # ---- metrics and probes ------------------------------------------------------------

    def metrics(self) -> str:
        settings = self._ctx.settings
        try:
            specs = self._specs()
        except ValidationError:
            specs = []
        bars = None
        from stonks.production.universe import production_tickers

        if settings.production.universe:
            try:
                with self._ctx.lake() as lake:
                    universe = production_tickers(
                        lake, settings.production.universe, self._clock().date()
                    )
                    bars = latest_daily_bars(lake, universe)
            except Exception as exc:  # data age is optional; the rest still renders
                _log.warning("metrics.data_age_failed", error_type=type(exc).__name__)
        text = metrics_text(settings.state.path, now=self._clock(), specs=specs, latest_bars=bars)
        text += self._http_metrics()
        return text + self._lab_queue_metrics() + self._engine_metrics() + self._assistant_metrics()

    def _http_metrics(self) -> str:
        """Requests, errors, latency and saturation of this API process
        (REQ-QUAL-OBS-4), and how long its start took. Empty outside it."""
        services = self._services
        metrics = getattr(services, "http_metrics", None)
        if metrics is None:
            return ""
        in_progress, streams = services.requests.counts()
        text = metrics.render(
            in_progress=in_progress, streams=streams, lanes=services.runner.lane_waits()
        )
        if services.start_seconds is None:
            return text
        return text + render_prometheus(
            [
                MetricFamily(
                    "stonks_api_start_seconds",
                    "Seconds the API spent migrating and opening its stores before it served.",
                    "gauge",
                    [Sample(services.start_seconds)],
                )
            ]
        )

    def _assistant_metrics(self) -> str:
        """The chat's turns, speed, queue and cuts (CHAT-OBS-4), and its model
        switches (CHAT-MODEL-36) when the slot runs."""
        services = getattr(self, "_services", None)
        text = ""
        chat = getattr(services, "assistant_chat", None)
        runtime = getattr(chat, "runtime", None)
        if chat is not None and runtime is not None:
            try:
                text += runtime.metrics.render(queue_depth=chat.store.queue_depth())
            except Exception as exc:
                _log.warning("metrics.assistant_chat_failed", error_type=type(exc).__name__)
        slot = getattr(getattr(services, "assistant", None), "slot", None)
        if slot is None:
            return text
        try:
            return text + slot.metrics_text()
        except Exception as exc:
            _log.warning("metrics.assistant_failed", error_type=type(exc).__name__)
            return text

    def _engine_metrics(self) -> str:
        """Roadmap 21.3.4: stream and engine families from the engine's
        status row (empty with no engine or when it can't be read)."""
        from stonks.engine.status import engine_metrics_text

        monitor = self._ctx.settings.streaming.monitor
        try:
            return engine_metrics_text(
                self._ctx.settings.state.path,
                now=self._clock(),
                stale_after=timedelta(seconds=monitor.stale_after_seconds),
            )
        except Exception as exc:
            _log.warning("metrics.engine_failed", error_type=type(exc).__name__)
            return ""

    def _lab_queue_metrics(self) -> str:
        """Roadmap 14.9: the lab worker queue (empty when it can't be read)."""
        from stonks.lab.offload.health import metrics_text as lab_queue_metrics

        try:
            with self._ctx.state() as state:
                return lab_queue_metrics(
                    state,
                    now=self._clock(),
                    lease_seconds=self._ctx.settings.lab.offload.lease_seconds,
                )
        except Exception as exc:
            _log.warning("metrics.lab_queue_failed", error_type=type(exc).__name__)
            return ""

    def readiness(self) -> ProbeView:
        probe = readiness(self._ctx.settings.state.path, self._ctx.settings.lake.path)
        checks = dict(probe.checks)
        problem = self._ctx.lake_problem
        if problem is not None:
            return _probe(False, {**checks, "lake": problem}, "readiness")
        # The lake file can exist long before it is open: until the start has
        # migrated both stores and holds the lake, this is not ready.
        if checks.get("lake") == "ok" and not self._ctx.started:
            checks["lake"] = "not open yet"
        return _probe(probe.ok and self._ctx.started, checks, "readiness")

    def liveness(self) -> ProbeView:
        checks = {"process": "ok"}
        ok = liveness().ok
        handle = self.handle
        if handle is not None:
            silence = max(timedelta(minutes=5), timedelta(seconds=3 * self.config.watchdog_seconds))
            sched = scheduler_liveness(self._store(), now=self._clock(), max_silence=silence)
            alive = sched.ok and handle.thread.is_alive()
            checks["scheduler"] = "ok" if alive else sched.checks.get("scheduler", "fail")
            ok = ok and alive
        return _probe(ok, checks, "liveness")
