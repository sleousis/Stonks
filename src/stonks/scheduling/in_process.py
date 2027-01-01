"""The ``in_process`` backend: the scheduler inside ``stonks serve``.

For single-process installs. Jobs go through the API process's own app
services and :class:`~stonks.app.jobs.JobRunner`, so they share its lanes:
an ingest waits behind (never beside) other lake writers, and a tick
never runs next to another tick. The API lifespan starts it with
:func:`start_in_process_scheduler` and stops it with
:meth:`SchedulerHandle.stop`.

The actions mirror the ``api`` backend and read their results the same
way (:func:`~stonks.scheduling.api_backend.tick_job_outcome` and friends).
"""

from __future__ import annotations

import contextlib
import threading
import time
from dataclasses import dataclass
from typing import Any

from stonks.logging import get_logger
from stonks.scheduling.api_backend import (
    TERMINAL_JOB_STATUSES,
    JobWaitTimeoutError,
    backup_job_outcome,
    calendar_job_outcome,
    calendar_refresh_body,
    ensure_body,
    ensure_step,
    health_view_outcome,
    ingest_job_outcome,
    ingest_window,
    retrain_job_outcome,
    tick_job_outcome,
)
from stonks.scheduling.config import SchedulerConfig, scheduler_config_from
from stonks.scheduling.jobs import (
    SCHEDULER_ACTOR,
    ActionRegistry,
    JobExecutor,
    JobOutcome,
    JobParkedForRestart,
    RunContext,
    RunPausedForRestart,
    borrow_markets,
    briefing_outcome,
    build_job_specs,
    cancel_after,
    cleanup_outcome,
    closed_day_outcome,
    estimates_body,
    fund_lists_body,
    fx_body,
    ingest_universe,
    job_is_scoped,
    job_universe,
    metadata_outcome,
    metadata_request,
    no_estimates,
    no_fund_lists,
    no_gateways,
    options_snapshot_body,
    own_list_names,
    price_source,
    retention_outcome,
    retrain_body,
    stream_final_body,
    stream_off,
    universes_outcome,
)

IN_PROCESS_ACTIONS = ActionRegistry("in_process")

_log = get_logger("stonks.scheduling.in_process")


class InProcessExecutor(JobExecutor):
    backend = "in_process"

    def __init__(
        self, services: Any, *, timeout_seconds: float = 3 * 3600, reruns: bool = True
    ) -> None:
        """``reruns``: a scheduler in this process starts a paused run again
        after a restart. Without one the job a run waits for stays held and
        starts by itself."""
        #: ``stonks.app.services.Services`` of the running API.
        self.services = services
        self._timeout = timeout_seconds
        self.reruns = reruns

    def actions(self) -> set[str]:
        return set(IN_PROCESS_ACTIONS.names())

    def execute(self, ctx: RunContext) -> JobOutcome:
        return IN_PROCESS_ACTIONS.get(ctx.spec.action)(ctx)

    def run_job(
        self, job: Any, kind: str, result_model: Any, *, cancel_after: float | None = None
    ) -> tuple[str, str | None, Any, str]:
        """Wait for a submitted job; its result as a plain dict when it succeeded.
        A job still at work after ``cancel_after`` seconds is asked to stop
        (it does so after the ticker in hand), so it lets the lake go.

        While the app drains for a restart a job that has not started waits
        for the restart, and the drain waits for this run. So the run gives
        way (REQ-OPS-CD-68): it takes the job back and starts again after the
        restart. A job that parked keeps its work and goes on by itself."""
        limit = self._timeout if cancel_after is None else min(cancel_after, self._timeout)
        begun = time.monotonic()
        runner = self.services.runner
        while True:
            left = max(0.0, limit - (time.monotonic() - begun))
            final = runner.wait(job.id, timeout=left, until_paused=True)
            if final.status != "queued":
                break
            if runner.pausing:
                if final.parked or not self.reruns:
                    raise JobParkedForRestart(job.id)
                if self.withdraw(job.id):
                    raise RunPausedForRestart()
            elif time.monotonic() - begun >= limit or not (final.parked or final.held):
                break
            time.sleep(0.02)  # the drain was lifted: the job goes on
        if final.status not in TERMINAL_JOB_STATUSES:
            # a wait that ends early is the app stopping, never a slow job
            if cancel_after is not None and time.monotonic() - begun >= limit:
                self._cancel(job.id)
            raise JobWaitTimeoutError(f"job {job.id} still {final.status} after timeout")
        result = None
        if final.status == "succeeded":
            result = self.services.jobs.typed_result(job.id, kind, result_model).model_dump(
                mode="json"
            )
        elif final.status == "failed" and final.result:
            # nothing crashed: the work ended with nothing done and says so
            return final.status, final.error, final.result, job.id
        # the raw error of a crash (a PreTickError) classifies the outcome
        return final.status, final.error_detail or final.error, result, job.id

    def withdraw(self, job_id: str) -> bool:
        """Take back a job that has not started, so the run that asked for it
        can ask again. False when it started in the meantime."""
        from stonks.app.errors import ConflictError

        try:
            self.services.runner.store.cancel(job_id)
        except ConflictError:
            return False
        _log.info("scheduler.job_withdrawn", job_id=job_id)
        return True

    def job_of(self, job_id: str | None) -> Any:
        """A job an earlier part of the run left, or ``None`` when it is gone."""
        from stonks.app.errors import NotFoundError

        if job_id is None:
            return None
        with contextlib.suppress(NotFoundError):
            return self.services.runner.store.get(job_id)
        return None

    def _cancel(self, job_id: str) -> None:
        from stonks.app.errors import ConflictError

        _log.warning("scheduler.job_cancelled_late", job_id=job_id)
        with contextlib.suppress(ConflictError):  # it ended in the meantime
            self.services.runner.cancel(job_id)

    def members(self, universe_id: str, day: Any) -> list[str]:
        """A stored universe's members on ``day`` (``job_universe`` resolver)."""
        return self.services.universes.members(universe_id, day).tickers

    def open_lake(self) -> Any:
        """The server's own lake connection (a context manager): the jobs
        that run their action in this process read the lake through it,
        since the process holding the lake cannot open it again read only."""
        return self.services.context.lake()

    def asset_classes(self, universe: list[str]) -> dict[str, str]:
        with self.services.context.lake() as lake:
            return lake.get_asset_classes(universe)


def _executor(ctx: RunContext) -> InProcessExecutor:
    executor = ctx.executor
    if not isinstance(executor, InProcessExecutor):  # pragma: no cover - wiring error
        raise TypeError("in_process actions need an InProcessExecutor")
    return executor


@IN_PROCESS_ACTIONS.register("ingest_prices")
def in_process_ingest_prices(ctx: RunContext) -> JobOutcome:
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    ex = _executor(ctx)
    universe = ingest_universe(ctx, ex.members, watched=True)
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, universe, ex.asset_classes(universe))
    if closed is not None:
        return closed
    since, until = ingest_window(ctx)
    job = ex.services.ingest.submit(
        IngestRequest(
            kind="prices",
            source=price_source(ctx),  # type: ignore[arg-type]
            tickers=universe,
            since=since,
            until=until,
        ),
        # trading work: first in line on the lake_write lane (SCHED-20)
        priority=True,
    )
    return ingest_job_outcome(
        *ex.run_job(job, INGEST_JOB, IngestResultView, cancel_after=cancel_after(ctx))
    )


@IN_PROCESS_ACTIONS.register("ingest_metadata")
def in_process_ingest_metadata(ctx: RunContext) -> JobOutcome:
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    ex = _executor(ctx)
    universe = ingest_universe(ctx, ex.members)
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, universe, ex.asset_classes(universe))
    if closed is not None:
        return closed
    job = ex.services.ingest.submit(
        IngestRequest.model_validate(metadata_request(ctx, universe)),
        # the price ingest and the tick wait for the splits (SCHED-20)
        priority=True,
    )
    status, error, result, job_id = ex.run_job(
        job, INGEST_JOB, IngestResultView, cancel_after=cancel_after(ctx)
    )
    outcome = ingest_job_outcome(status, error, result, job_id)
    return metadata_outcome(ctx, outcome, (result or {}).get("events_unread") or [])


@IN_PROCESS_ACTIONS.register("ingest_borrow")
def in_process_ingest_borrow(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    markets = borrow_markets(ctx)
    if markets is None:
        return no_gateways()
    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest(kind="borrow", markets=markets))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("ingest_funds")
def in_process_ingest_funds(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    body = fund_lists_body(ctx)
    if body is None:
        return no_fund_lists()
    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest.model_validate(body))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("stream_final")
def in_process_stream_final(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    body = stream_final_body(ctx)
    if body is None:
        return stream_off()
    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest.model_validate(body))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("ingest_fx")
def in_process_ingest_fx(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest.model_validate(fx_body(ctx)))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("estimates_refresh")
def in_process_estimates_refresh(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    body = estimates_body(ctx)
    if body is None:
        return no_estimates()
    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest.model_validate(body))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("options_chain_snapshot")
def in_process_options_chain_snapshot(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.ingest import INGEST_JOB, IngestRequest, IngestResultView

    ex = _executor(ctx)
    job = ex.services.ingest.submit(IngestRequest.model_validate(options_snapshot_body(ctx)))
    return ingest_job_outcome(*ex.run_job(job, INGEST_JOB, IngestResultView))


@IN_PROCESS_ACTIONS.register("tick")
def in_process_tick(ctx: RunContext) -> JobOutcome:
    from stonks.app.ticks import TICK_JOB, TickRequest, TickResultView

    ex = _executor(ctx)
    universe = job_universe(ctx, ex.members)
    names = list(dict.fromkeys([*universe, *own_list_names(ctx, ex.members)]))
    if not names:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, names, ex.asset_classes(names))
    if closed is not None:
        return closed
    job = ex.services.ticks.submit(
        TickRequest(
            as_of=ctx.fire.as_of,
            tickers=universe,
            scoped=job_is_scoped(ctx),
            bars_due_at=ctx.fire.scheduled_for,
            dry_run=bool(ctx.params.get("dry_run", False)),
        )
    )
    return tick_job_outcome(*ex.run_job(job, TICK_JOB, TickResultView))


@IN_PROCESS_ACTIONS.register("health")
def in_process_health(ctx: RunContext) -> JobOutcome:
    ex = _executor(ctx)
    view = ex.services.operations.run_health(
        job_universe(ctx, ex.members), actor="service:scheduler"
    )
    return health_view_outcome(ctx, view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("offsite_backup")
def in_process_offsite_backup(ctx: RunContext) -> JobOutcome:
    """Backup files only: runs here on every backend."""
    from stonks.scheduling.local import offsite_backup_action

    return offsite_backup_action(ctx)


@IN_PROCESS_ACTIONS.register("restore_drill")
def in_process_restore_drill(ctx: RunContext) -> JobOutcome:
    """A scratch restore: runs here on every backend."""
    from stonks.scheduling.local import restore_drill_action

    return restore_drill_action(ctx)


@IN_PROCESS_ACTIONS.register("speed_check")
def in_process_speed_check(ctx: RunContext) -> JobOutcome:
    """Makes the snapshot fresh through the server's own lake, then times
    reads on the copy (REQ-OPS-PERF-13)."""
    from stonks.scheduling.local import speed_check_outcome

    return speed_check_outcome(ctx, _executor(ctx).open_lake)


@IN_PROCESS_ACTIONS.register("report")
def in_process_report(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import report_action

    return report_action(ctx)


# ---- hosting inside stonks serve --------------------------------------------------


@dataclass
class SchedulerHandle:
    scheduler: Any
    thread: threading.Thread
    lock: Any
    #: The notification delivery worker's thread (``None``: switched off).
    delivery: Any = None

    def stop(self, timeout: float = 30.0) -> None:
        """Ask the loop to stop, wait for the running job, release the lock."""
        self.scheduler.request_stop()
        if self.delivery is not None:
            self.delivery.stop(timeout=timeout)
        self.thread.join(timeout=timeout)
        self.lock.release()


def start_in_process_scheduler(
    services: Any,
    settings: Any,
    *,
    config: SchedulerConfig | None = None,
    notifier: Any = None,
) -> SchedulerHandle | None:
    """Start the scheduler on a daemon thread of the API process.

    Returns None (with a warning) when ``[scheduler].enabled`` is false or
    another scheduler already holds the lock (e.g. a separate worker), so
    the API starts either way.
    """
    from stonks.engine.deadman import engine_deadman_from_settings
    from stonks.notify import notifier_from_settings
    from stonks.scheduling.deadman import DeadlineWatchdog, HttpPinger, alive_pings
    from stonks.scheduling.runs import RunStore
    from stonks.scheduling.scheduler import (
        Scheduler,
        SchedulerAlreadyRunningError,
        acquire_scheduler_lock,
    )
    from stonks.slo.probe import api_probe_from_settings

    config = config or scheduler_config_from(settings)
    if not config.enabled:
        return None
    executor = InProcessExecutor(services, timeout_seconds=config.job_timeout_minutes * 60)
    specs = build_job_specs(config, actions=executor.actions())
    try:
        lock = acquire_scheduler_lock(config, settings.state.path)
    except SchedulerAlreadyRunningError as exc:
        _log.warning("scheduler.in_process_not_started", reason=str(exc))
        return None
    store = RunStore(settings.state.path)
    store.migrate()
    notifier = notifier or notifier_from_settings(settings)
    pinger = HttpPinger(timeout_seconds=config.ping_timeout_seconds)
    scheduler = Scheduler(
        specs,
        store,
        settings=settings,
        notifier=notifier,
        config=config,
        pinger=pinger,
        executor=executor,
        settings_provider=_context_settings(services),
    )
    thread = threading.Thread(
        target=scheduler.run_forever,
        kwargs={
            "watchdog": DeadlineWatchdog(
                specs,
                store,
                notifier,
                extra_checks=[
                    engine_deadman_from_settings(settings, store, notifier),
                    api_probe_from_settings(settings),
                    *alive_pings(config, pinger),
                ],
            )
        },
        name="stonks-scheduler",
        daemon=True,
    )
    thread.start()
    from stonks.scheduling.delivery import start_delivery_worker

    return SchedulerHandle(scheduler, thread, lock, delivery=start_delivery_worker(settings))


def _context_settings(services: Any) -> Any:
    """The server's effective settings (console overrides re-read every
    few seconds), or ``None`` for a container without an app context."""
    context = getattr(services, "context", None)
    if context is None:
        return None
    return lambda: context.settings


@IN_PROCESS_ACTIONS.register("backup")
def in_process_backup(ctx: RunContext) -> JobOutcome:
    """On the server's ``lake_write`` lane, through its own lake connection."""
    from stonks.app.backups import BACKUP_JOB, BackupResultView

    ex = _executor(ctx)
    job = ex.services.backups.submit()
    return backup_job_outcome(*ex.run_job(job, BACKUP_JOB, BackupResultView))


@IN_PROCESS_ACTIONS.register("price_alerts")
def in_process_price_alerts(ctx: RunContext) -> JobOutcome:
    """Every person's price alert rules against the latest closes, or the
    latest 1m bars (``intraday``, skipped while streaming is off)."""
    from stonks.app.price_alerts import intraday_check_off

    intraday = bool(ctx.params.get("intraday"))
    if intraday and (off := intraday_check_off(ctx.settings)):
        return JobOutcome("skipped", {"reason": off})
    out = _executor(ctx).services.price_alerts.evaluate(as_of=ctx.fire.as_of, intraday=intraday)
    return JobOutcome("succeeded", out.as_dict())


@IN_PROCESS_ACTIONS.register("plans")
def in_process_plans(ctx: RunContext) -> JobOutcome:
    """Every due plan date of every person (REQ-LEAD-PLAN-2)."""
    out = _executor(ctx).services.plans.run(as_of=ctx.fire.as_of)
    return JobOutcome("succeeded", out.as_dict())


@IN_PROCESS_ACTIONS.register("futures_roll")
def in_process_futures_roll(ctx: RunContext) -> JobOutcome:
    """Paper futures marked and rolled on the server's lake (REQ-LEAD-FUT-4)."""
    from stonks.scheduling.local import futures_outcome, no_futures_book

    services = _executor(ctx).services
    skip = no_futures_book(services.context.settings)
    if skip is not None:
        return skip
    return futures_outcome(services.futures.run(as_of=ctx.fire.as_of).as_dict())


@IN_PROCESS_ACTIONS.register("record_updates")
def in_process_record_updates(ctx: RunContext) -> JobOutcome:
    """Each public record written again after a month end (REQ-LEAD-PUB-7)."""
    from stonks.scheduling.local import record_updates_outcome

    view = _executor(ctx).services.records.update_published()
    return record_updates_outcome(view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("record_timestamps")
def in_process_record_timestamps(ctx: RunContext) -> JobOutcome:
    """Outside timestamps of sealed records on the server's state file
    (REQ-LEAD-SEAL-4)."""
    from stonks.scheduling.local import record_timestamps_outcome

    return record_timestamps_outcome(_executor(ctx).services.context.settings)


@IN_PROCESS_ACTIONS.register("exchange_checks")
def in_process_exchange_checks(ctx: RunContext) -> JobOutcome:
    """Crypto exchange keys and the EU register on the server's state file
    (REQ-LEAD-COIN-7, -9)."""
    from stonks.scheduling.local import exchange_checks_outcome

    return exchange_checks_outcome(_executor(ctx).services.context.settings, ctx.now)


@IN_PROCESS_ACTIONS.register("account_cleanup")
def in_process_account_cleanup(ctx: RunContext) -> JobOutcome:
    """Open sign-up housekeeping on the server's state file."""
    from stonks.signup.cleanup import run_cleanup

    return cleanup_outcome(run_cleanup(_executor(ctx).services.context.settings))


@IN_PROCESS_ACTIONS.register("retention")
def in_process_retention(ctx: RunContext) -> JobOutcome:
    """The retention table on the server's own stores."""
    from stonks.app.data_rules import RetentionRequest, RetentionService

    if not ctx.settings.retention.enabled:
        return JobOutcome("skipped", {"reason": "[retention] enabled = false"})
    service = RetentionService(_executor(ctx).services.context)
    view = service.run(None, RetentionRequest())
    return retention_outcome(view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("api_housekeeping")
def in_process_api_housekeeping(ctx: RunContext) -> JobOutcome:
    """State only: old jobs, idempotency answers, token expiry notices."""
    from stonks.app.housekeeping import run_api_housekeeping

    return JobOutcome("succeeded", run_api_housekeeping(_executor(ctx).services.context.settings))


@IN_PROCESS_ACTIONS.register("notification_digest")
def in_process_notification_digest(ctx: RunContext) -> JobOutcome:
    """Every person's due daily summaries, on the server's state file."""
    return JobOutcome("succeeded", _executor(ctx).services.notifications.run_digests())


@IN_PROCESS_ACTIONS.register("screen_alerts")
def in_process_screen_alerts(ctx: RunContext) -> JobOutcome:
    """Every due screen alert of every person on the day's data."""
    out = _executor(ctx).services.screen_alerts.evaluate(as_of=ctx.fire.as_of)
    return JobOutcome("succeeded", out.as_dict())


@IN_PROCESS_ACTIONS.register("price_check")
def in_process_price_check(ctx: RunContext) -> JobOutcome:
    """The second-source price check through the server's own stores."""
    from stonks.scheduling.local import price_check_outcome

    if not ctx.settings.production.price_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    view = _executor(ctx).services.price_checks.run(ctx.fire.as_of)
    return price_check_outcome(ctx, view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("sample_check")
def in_process_sample_check(ctx: RunContext) -> JobOutcome:
    """The monthly sampled check of stored history through the server's
    own stores (REQ-LEAD-HIST-13)."""
    from stonks.scheduling.local import sample_check_outcome

    if not ctx.settings.production.sample_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    view = _executor(ctx).services.sample_checks.run(now=ctx.now)
    return sample_check_outcome(ctx, view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("briefings")
def in_process_briefings(ctx: RunContext) -> JobOutcome:
    """Research-only briefings through the server's own app (roadmap 23.8)."""
    import anyio

    services = _executor(ctx).services
    kind = str(ctx.params.get("kind", "pre_open"))
    view = anyio.run(services.briefings.run, kind, ctx.fire.as_of)
    return briefing_outcome(view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("assistant_purge")
def in_process_assistant_purge(ctx: RunContext) -> JobOutcome:
    """Purge old and deleted chats in the server (agentic chat 6.10)."""
    purged = _executor(ctx).services.assistant_chat.purge()
    return JobOutcome("succeeded", {"purged": purged})


@IN_PROCESS_ACTIONS.register("model_retrain")
def in_process_model_retrain(ctx: RunContext) -> JobOutcome:
    """Refit on the server's JobRunner; each fit becomes a candidate version."""
    from stonks.app.model_versions import RETRAIN_JOB, RetrainRequest, RetrainResultView

    ex = _executor(ctx)
    job = ex.services.model_versions.submit_retrain(
        RetrainRequest.model_validate(retrain_body(ctx)), actor=SCHEDULER_ACTOR
    )
    return retrain_job_outcome(*ex.run_job(job, RETRAIN_JOB, RetrainResultView))


@IN_PROCESS_ACTIONS.register("lab_verify")
def in_process_lab_verify(ctx: RunContext) -> JobOutcome:
    """Rerun on the server's JobRunner; a moved result raises an alert."""
    from stonks.app.lab_verify import VERIFY_JOB, VerifyRequest, VerifyResultView
    from stonks.scheduling.jobs import verify_body, verify_outcome

    ex = _executor(ctx)
    job = ex.services.lab_verify.submit(VerifyRequest.model_validate(verify_body(ctx)))
    status, error, result, job_id = ex.run_job(job, VERIFY_JOB, VerifyResultView)
    if status != "succeeded" or result is None:
        return JobOutcome("failed", {"job_id": job_id, "error": error})
    return verify_outcome(result, job_id)


@IN_PROCESS_ACTIONS.register("ideas_recheck")
def in_process_ideas_recheck(ctx: RunContext) -> JobOutcome:
    """Check the due built-in ideas on the server's JobRunner (REQ-LEAD-IDEA-3)."""
    from stonks.app.ideas_recheck import RECHECK_JOB, RecheckRequest, RecheckResultView
    from stonks.scheduling.jobs import recheck_body, recheck_outcome

    ex = _executor(ctx)
    job = ex.services.ideas_recheck.submit(RecheckRequest.model_validate(recheck_body(ctx)))
    status, error, result, job_id = ex.run_job(job, RECHECK_JOB, RecheckResultView)
    if status != "succeeded" or result is None:
        return JobOutcome("failed", {"job_id": job_id, "error": error})
    return recheck_outcome(result, job_id)


@IN_PROCESS_ACTIONS.register("connections_sync")
def in_process_connections_sync(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import connections_sync_action

    return connections_sync_action(ctx)


@IN_PROCESS_ACTIONS.register("universes_refresh")
def in_process_universes_refresh(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane. A restart
    pauses it between two jobs; it goes on with the universes left."""
    from stonks.app.universes import (
        UNIVERSE_ENSURE_JOB,
        UNIVERSE_REFRESH_JOB,
        EnsureDataRequest,
        UniverseRefreshView,
    )
    from stonks.ingest.ensure import EnsureReport

    ex = _executor(ctx)
    service = ex.services.universes
    results: dict[str, dict[str, Any]] = dict(ctx.resume.get("universes") or {})
    #: The universe a restart stopped at: refreshed, its bars not all fetched.
    begun: dict[str, Any] = dict(ctx.resume.get("begun") or {})
    for universe in service.list():
        if universe.id in results:
            continue
        resumed = begun if begun.get("universe") == universe.id else {}
        step: dict[str, Any] = dict(resumed.get("step") or {})
        if not step:
            job = service.submit_refresh(universe.id)
            try:
                status, error, result, _ = ex.run_job(
                    job, UNIVERSE_REFRESH_JOB, UniverseRefreshView
                )
            except (JobParkedForRestart, RunPausedForRestart) as exc:
                if not ex.reruns:
                    raise
                if isinstance(exc, JobParkedForRestart):
                    ex.withdraw(job.id)  # this run asks for it again
                raise RunPausedForRestart({"universes": results}) from None
            step = {"refresh": status}
            if error:
                step["refresh_error"] = error
            if result is not None:
                step["members"] = result.get("members")
        if step["refresh"] == "succeeded" and ctx.params.get("ensure", True):
            e_job = ex.job_of(resumed.get("job_id"))
            if e_job is None:
                request = EnsureDataRequest.model_validate(ensure_body(ctx))
                e_job = service.submit_ensure(universe.id, request)
            try:
                e_status, e_error, e_result, _ = ex.run_job(
                    e_job, UNIVERSE_ENSURE_JOB, EnsureReport
                )
            except (JobParkedForRestart, RunPausedForRestart) as exc:
                if not ex.reruns:
                    raise
                # A parked fetch goes on by itself: wait for that one.
                left = {"universe": universe.id, "step": step}
                if isinstance(exc, JobParkedForRestart):
                    left["job_id"] = e_job.id
                raise RunPausedForRestart({"universes": results, "begun": left}) from None
            step |= ensure_step(e_status, e_error, e_result)
        results[universe.id] = step
    return universes_outcome(results)


@IN_PROCESS_ACTIONS.register("broker_health")
def in_process_broker_health(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import broker_health_action

    return broker_health_action(ctx)


@IN_PROCESS_ACTIONS.register("live_margin")
def in_process_live_margin(ctx: RunContext) -> JobOutcome:
    """State DB and the gateway only: runs in this process."""
    from stonks.scheduling.local import live_margin_action

    return live_margin_action(ctx)


@IN_PROCESS_ACTIONS.register("live_reconcile")
def in_process_live_reconcile(ctx: RunContext) -> JobOutcome:
    """State DB and the gateway only: runs in this process."""
    from stonks.scheduling.local import live_reconcile_action

    return live_reconcile_action(ctx)


@IN_PROCESS_ACTIONS.register("ibkr_reauth_reminder")
def in_process_ibkr_reauth_reminder(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import ibkr_reauth_reminder_action

    return ibkr_reauth_reminder_action(ctx)


@IN_PROCESS_ACTIONS.register("calendars_refresh")
def in_process_calendars_refresh(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.calendars import (
        CALENDAR_REFRESH_JOB,
        CalendarRefreshRequest,
        CalendarRefreshView,
    )

    ex = _executor(ctx)
    job = ex.services.calendars.submit_refresh(
        CalendarRefreshRequest.model_validate(calendar_refresh_body(ctx))
    )
    status, error, result, job_id = ex.run_job(job, CALENDAR_REFRESH_JOB, CalendarRefreshView)
    return calendar_job_outcome(status, error, result, job_id)


@IN_PROCESS_ACTIONS.register("backfill_topup")
def in_process_backfill_topup(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action, on the server's ``lake_write`` lane."""
    from stonks.app.backfill_topup import (
        BACKFILL_TOPUP_JOB,
        BackfillTopupRequest,
        BackfillTopupView,
    )
    from stonks.scheduling.jobs import backfill_topup_body, backfill_topup_outcome

    ex = _executor(ctx)
    job = ex.services.backfill_topup.submit(
        BackfillTopupRequest.model_validate(backfill_topup_body(ctx))
    )
    status, error, result, job_id = ex.run_job(job, BACKFILL_TOPUP_JOB, BackfillTopupView)
    return backfill_topup_outcome(status, error, result, job_id)


@IN_PROCESS_ACTIONS.register("backfill_refresh")
def in_process_backfill_refresh(ctx: RunContext) -> JobOutcome:
    """Like the ``api`` action."""
    from stonks.scheduling.jobs import backfill_refresh_wait

    backfill = _executor(ctx).services.backfill
    wait = backfill_refresh_wait(backfill.status().state)
    if wait is not None:
        return JobOutcome("skipped", {"reason": wait})
    view = backfill.resume(actor=SCHEDULER_ACTOR, reason=f"scheduled job {ctx.spec.name}")
    return JobOutcome("succeeded", {"state": view.state})


@IN_PROCESS_ACTIONS.register("data_plan_reminders")
def in_process_data_plan_reminders(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import data_plan_reminders_action

    return data_plan_reminders_action(ctx)


@IN_PROCESS_ACTIONS.register("controls_review")
def in_process_controls_review(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import controls_review_action

    return controls_review_action(ctx)


@IN_PROCESS_ACTIONS.register("lab_stalls")
def in_process_lab_stalls(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import lab_stalls_action

    return lab_stalls_action(ctx)


@IN_PROCESS_ACTIONS.register("platform_alerts")
def in_process_platform_alerts(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import platform_alerts_action

    return platform_alerts_action(ctx)


@IN_PROCESS_ACTIONS.register("slo_report")
def in_process_slo_report(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import slo_report_action

    return slo_report_action(ctx)


@IN_PROCESS_ACTIONS.register("pnl_agreement")
def in_process_pnl_agreement(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import pnl_agreement_action

    return pnl_agreement_action(ctx)


@IN_PROCESS_ACTIONS.register("strategy_reviews")
def in_process_strategy_reviews(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import strategy_reviews_action

    return strategy_reviews_action(ctx)


@IN_PROCESS_ACTIONS.register("live_submit")
def in_process_live_submit(ctx: RunContext) -> JobOutcome:
    """Order tickets live in the state DB only, so every backend sends them
    the same way (the lake is not needed)."""
    from stonks.scheduling.local import live_submit_action

    return live_submit_action(ctx)


@IN_PROCESS_ACTIONS.register("options_live")
def in_process_options_live(ctx: RunContext) -> JobOutcome:
    """Live options read the state DB and the broker only (roadmap 17.8)."""
    from stonks.scheduling.local import options_live_action

    return options_live_action(ctx)


@IN_PROCESS_ACTIONS.register("options_strategies")
def in_process_options_strategies(ctx: RunContext) -> JobOutcome:
    """The options strategies that run each day, on the server's lake
    (REQ-LEAD-OPT-1)."""
    from stonks.scheduling.local import options_strategies_outcome

    return options_strategies_outcome(_executor(ctx).services.option_strategies, ctx.fire.as_of)


@IN_PROCESS_ACTIONS.register("stop_watch")
def in_process_stop_watch(ctx: RunContext) -> JobOutcome:
    """The check for entries with no stop reads the state DB and the splits, so every
    backend runs it the same way (REQ-EXEC-DOWN-4)."""
    from stonks.scheduling.local import stop_watch_action

    return stop_watch_action(ctx)


@IN_PROCESS_ACTIONS.register("halt_cancels")
def in_process_halt_cancels(ctx: RunContext) -> JobOutcome:
    """The kill switch's queued cancels live in the state DB and go to the
    broker, so every backend sends them the same way (REQ-EXEC-HALT-10)."""
    from stonks.scheduling.local import halt_cancels_action

    return halt_cancels_action(ctx)


@IN_PROCESS_ACTIONS.register("algo_slices")
def in_process_algo_slices(ctx: RunContext) -> JobOutcome:
    """Child slices of parent orders live in the state DB and at the
    broker, so every backend works them the same way (roadmap 23.16)."""
    from stonks.scheduling.local import algo_slices_action

    return algo_slices_action(ctx)


@IN_PROCESS_ACTIONS.register("live_stops")
def in_process_live_stops(ctx: RunContext) -> JobOutcome:
    """Protective stops live in the state DB and at the broker, so every
    backend syncs them the same way (the lake only for the ATR and splits, read only)."""
    from stonks.scheduling.local import live_stops_action

    return live_stops_action(ctx)


@IN_PROCESS_ACTIONS.register("live_gate_days")
def in_process_live_gate_days(ctx: RunContext) -> JobOutcome:
    """The gate metrics, and the record of each real-money portfolio, read
    through the server's own lake connection."""
    from stonks.scheduling.local import live_gate_days_outcome

    return live_gate_days_outcome(ctx, lambda: _executor(ctx).services.context.lake())


@IN_PROCESS_ACTIONS.register("trial_reruns")
def in_process_trial_reruns(ctx: RunContext) -> JobOutcome:
    """The weekly reruns through the server's own lake connection
    (REQ-LEAD-GAP-9)."""
    from stonks.scheduling.local import trial_reruns_outcome

    view = _executor(ctx).services.reruns.trial_reruns(ctx.fire.as_of)
    return trial_reruns_outcome(view.model_dump(mode="json"))


@IN_PROCESS_ACTIONS.register("engine_start")
def in_process_engine_start_action(ctx: RunContext) -> JobOutcome:
    """The engine is its own process, controlled through files next to the
    state DB, so every backend starts it the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_start_job

    return engine_start_job(ctx)


@IN_PROCESS_ACTIONS.register("engine_stop")
def in_process_engine_stop_action(ctx: RunContext) -> JobOutcome:
    """Every backend stops the engine the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_stop_job

    return engine_stop_job(ctx)
