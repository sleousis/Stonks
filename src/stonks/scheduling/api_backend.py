"""The ``api`` backend: start jobs through the running REST API.

``stonks serve`` holds the DuckDB lake read-write and DuckDB allows one
writing process per file, so a separate scheduler process must not open
it. This backend starts each job on the API's own job routes and waits on
``GET /api/jobs/{id}``, exactly as the MCP server does:

- ``ingest_prices``: ``POST /api/ingest/runs`` (kind ``prices``) for the
  universe over the last ``lookback_days`` up to the fire's date;
- ``ingest_metadata``: ``POST /api/ingest/runs`` with ``kind = metadata``;
- ``tick``: ``POST /api/ticks`` for the fire's date;
- ``health``: ``POST /api/health/run`` (checks plus the operational
  halt), alerting here when unhealthy;
- ``report``: reads only the state DB, so it runs in this process;
- ``model_retrain``: ``POST /api/model-versions/retrain`` for the fire's
  date (roadmap 22.6).

The closed-day check uses ticker suffixes for calendars (``.CC`` is
crypto, 24/7), since the lake's asset classes are out of reach here.

:class:`~stonks.scheduling.in_process.InProcessExecutor` runs the same
jobs on the JobRunner inside ``stonks serve``; both share the job-result
interpretation in :func:`tick_job_outcome` and :func:`health_view_outcome`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sqlite3
import threading
import time
from collections.abc import Callable, Mapping
from datetime import date, datetime, timedelta
from typing import Any

from stonks.logging import get_logger
from stonks.scheduling.api_client import (
    SchedulerApiClient,
    SchedulerApiError,
    SchedulerApiUnavailableError,
)
from stonks.scheduling.jobs import (
    OUTAGE_DETAIL,
    ActionRegistry,
    JobExecutor,
    JobLeftRunning,
    JobOutcome,
    MembersResolver,
    RunContext,
    borrow_markets,
    briefing_outcome,
    cancel_after,
    cleanup_outcome,
    closed_day_outcome,
    ensure_window,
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
    retrain_outcome,
    stream_final_body,
    stream_off,
    universes_outcome,
)

API_ACTIONS = ActionRegistry("api")

_log = get_logger("stonks.scheduling.api_backend")

TERMINAL_JOB_STATUSES = frozenset({"succeeded", "failed", "cancelled", "interrupted"})

#: How long the API may give no answer about a job before the run gives up.
#: A restart of the app takes a few minutes, and its jobs go on after it.
API_SILENCE_SECONDS = 10 * 60.0

#: Answers of an API that is starting, stopping or busy. They say nothing
#: about the job.
_NO_ANSWER = frozenset({502, 503, 504})

#: Error codes of a request whose work goes on in the server.
_STILL_RUNNING = frozenset({"timeout", "idempotency_key_in_flight"})

#: Substring of the tick's refusal to trade a date older than its latest
#: snapshot (``BackdatedTickError``): a late catch-up, not a failure.
_BACKDATED = "refusing to trade as_of"


class JobWaitTimeoutError(TimeoutError):
    pass


def tick_job_outcome(
    job_status: str, job_error: str | None, result: Mapping[str, Any] | None, job_id: str
) -> JobOutcome:
    """Interpret a finished tick job (API or JobRunner).

    A failed tick raised inside ``run_tick``, which already alerted;
    requests rejected before the tick started (backdated, bad universe) and
    failures before the tick recorded its row (``PreTickError``: the plan,
    a locked database) did not."""
    if job_status == "succeeded" and result is not None:
        detail = {
            "job_id": job_id,
            "tick_id": result.get("tick_id"),
            "tick_status": result.get("status"),
            "orders_placed": result.get("orders_placed"),
            "fills": result.get("fills"),
        }
        return JobOutcome("failed" if result.get("status") == "error" else "succeeded", detail)
    error = job_error or f"tick job {job_status}"
    if _BACKDATED in error:
        return JobOutcome("skipped", {"reason": "backdated", "job_id": job_id, "error": error})
    pre_tick = error.startswith(
        ("ValidationError", "ConflictError", "NotFoundError", "PreTickError")
    )
    return JobOutcome("failed", {"job_id": job_id, "error": error}, alerted=not pre_tick)


def ingest_job_outcome(
    job_status: str, job_error: str | None, result: Mapping[str, Any] | None, job_id: str
) -> JobOutcome:
    """Interpret a finished ingest job. One that failed for every ticker keeps
    its result, so an outage is still told from another failure."""
    if result is not None:
        detail = {
            "job_id": job_id,
            "ingest_run_id": result.get("run_id"),
            "ingest_status": result.get("status"),
            "tickers_ok": result.get("tickers_ok"),
            "tickers_failed": result.get("tickers_failed"),
        }
        if job_error:
            detail["error"] = job_error
        if result.get("outage"):
            detail |= OUTAGE_DETAIL
        failed = job_status != "succeeded" or result.get("status") == "error"
        return JobOutcome("failed" if failed else "succeeded", detail)
    return JobOutcome(
        "failed", {"job_id": job_id, "error": job_error or f"ingest job {job_status}"}
    )


def backup_job_outcome(
    job_status: str, job_error: str | None, result: Mapping[str, Any] | None, job_id: str
) -> JobOutcome:
    if job_status == "succeeded" and result is not None:
        return JobOutcome(
            "succeeded",
            {
                "job_id": job_id,
                "backup_id": result.get("backup_id"),
                "pruned": result.get("pruned"),
            },
        )
    return JobOutcome(
        "failed", {"job_id": job_id, "error": job_error or f"backup job {job_status}"}
    )


def retrain_job_outcome(
    job_status: str, job_error: str | None, result: Mapping[str, Any] | None, job_id: str
) -> JobOutcome:
    if job_status == "succeeded" and result is not None:
        return retrain_outcome(result, job_id)
    return JobOutcome(
        "failed", {"job_id": job_id, "error": job_error or f"retrain job {job_status}"}
    )


def health_view_outcome(ctx: RunContext, view: Mapping[str, Any]) -> JobOutcome:
    """A ``HealthReportView`` (as JSON) through the usual health alert."""
    from stonks.production.health import HealthCheck, HealthReport
    from stonks.scheduling.local import health_outcome

    checked_at = view.get("checked_at")
    report = HealthReport(
        checks=[
            HealthCheck(
                c["name"], bool(c["ok"]), c.get("detail", ""), warning=bool(c.get("warning"))
            )
            for c in view["checks"]
        ],
        checked_at=datetime.fromisoformat(checked_at)
        if isinstance(checked_at, str)
        else (checked_at or ctx.now),
    )
    return health_outcome(ctx, report)


def ingest_window(ctx: RunContext) -> tuple[str, str]:
    lookback = int(ctx.params.get("lookback_days", 7))
    return (ctx.fire.as_of - timedelta(days=lookback)).isoformat(), ctx.fire.as_of.isoformat()


class ApiExecutor(JobExecutor):
    backend = "api"

    def __init__(
        self,
        client: SchedulerApiClient,
        *,
        poll_seconds: float = 2.0,
        timeout_seconds: float = 3 * 3600,
        silence_seconds: float = API_SILENCE_SECONDS,
        sleep: Callable[[float], object] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
        stop: threading.Event | None = None,
    ) -> None:
        self.client = client
        self._poll = poll_seconds
        self._timeout = timeout_seconds
        self._silence = silence_seconds
        self._sleep = sleep
        self._monotonic = monotonic
        self._stop = stop
        #: What the last try of the run on this thread left at work.
        self._run = threading.local()

    def actions(self) -> set[str]:
        return set(API_ACTIONS.names())

    def execute(self, ctx: RunContext) -> JobOutcome:
        self._run.keep = ctx.keep
        self._run.left = self._still_there(ctx.resume)
        return API_ACTIONS.get(ctx.spec.action)(ctx)

    def _still_there(self, left: Mapping[str, Any]) -> dict[str, Any]:
        """The job the last try left, once the app answers for it: nothing
        when the app lost it, or when it ended without its work done."""
        if "job_id" not in left:
            return {}
        try:
            job = self.ask_about(left["job_id"], f"/api/jobs/{left['job_id']}")
        except JobLeftRunning as exc:
            exc.resume = dict(left)
            raise
        except SchedulerApiError as exc:
            if exc.status != 404:
                raise
            return {}
        ended_badly = job["status"] in TERMINAL_JOB_STATUSES and job["status"] != "succeeded"
        return {} if ended_badly else dict(left)

    def close(self) -> None:
        self.client.close()

    def bind_stop(self, stop: threading.Event) -> None:
        self._stop = stop

    def start_job(self, path: str, body: dict[str, Any]) -> dict[str, Any]:
        """Start a job, or find the one the last try left at work when it
        asked for the same. Returns what finds it again: its ``job_id`` and
        a hash of the request, which can name what somebody holds."""
        asked = hashlib.sha256(f"{path} {json.dumps(body, sort_keys=True)}".encode()).hexdigest()
        left = getattr(self._run, "left", None) or {}
        if left.get("asked") == asked:
            self._run.left = {}
            _log.info("scheduler.job_found_again", job_id=left["job_id"])
            return left
        started = {"job_id": str(self.client.post(path, body)["id"]), "asked": asked}
        with contextlib.suppress(sqlite3.Error):  # the job runs either way
            getattr(self._run, "keep", lambda resume: None)(started)
        return started

    def ask_about(self, job_id: str, path: str) -> Any:
        """``GET`` something about a job. An API that does not answer is asked
        again for ``silence_seconds``: it may be restarting, and the job goes
        on, or waits for the restart and then goes on."""
        since: float | None = None
        while True:
            try:
                return self.client.get(path)
            except SchedulerApiError as exc:
                away = isinstance(exc, SchedulerApiUnavailableError) or exc.status in _NO_ANSWER
                if not away:
                    raise
                now = self._monotonic()
                since = now if since is None else since
                if now - since >= self._silence:
                    raise JobLeftRunning(
                        f"The app gave no answer for {self._silence / 60:g} minutes, so what"
                        f" became of job {job_id} is not known. It may still be running.",
                        job_id,
                    ) from exc
            self._raise_if_stopping(job_id)
            self._sleep(self._poll)

    def _raise_if_stopping(self, job_id: str) -> None:
        if self._stop is not None and self._stop.is_set():
            raise JobWaitTimeoutError(f"scheduler stopping; job {job_id} keeps running in the API")

    def post_and_wait(self, path: str, body: dict[str, Any], *, key: str) -> Any:
        """``POST`` to a route that does its work before it answers, such as
        a rerun of every strategy on trial, and wait for that work as long as
        for a job. The server answers 503 ``timeout`` once its request budget
        is over and still finishes (REQ-API-JOBS-9). The same ``key`` again
        then gets the answer and never starts the work twice."""
        deadline = self._monotonic() + self._timeout
        while True:
            try:
                return self.client.post(path, body, key=key, timeout=self._timeout)
            except SchedulerApiError as exc:
                if exc.code not in _STILL_RUNNING:
                    raise
            if self._stop is not None and self._stop.is_set():
                raise JobWaitTimeoutError(f"scheduler stopping; {path} keeps running in the API")
            if self._monotonic() >= deadline:
                raise JobWaitTimeoutError(f"{path} still runs after timeout")
            self._sleep(self._poll)

    def wait_for_job(self, job_id: str, *, cancel_after: float | None = None) -> dict[str, Any]:
        """Poll ``GET /api/jobs/{id}`` until the job is terminal. An ingest
        job still at work after ``cancel_after`` seconds is asked to stop (it
        does so after the ticker in hand), so it lets the lake go."""
        limit = self._timeout if cancel_after is None else min(cancel_after, self._timeout)
        deadline = self._monotonic() + limit
        while True:
            job = self.ask_about(job_id, f"/api/jobs/{job_id}")
            if job["status"] in TERMINAL_JOB_STATUSES:
                return job
            self._raise_if_stopping(job_id)
            if self._monotonic() >= deadline:
                if cancel_after is not None:
                    _log.warning("scheduler.job_cancelled_late", job_id=job_id)
                    with contextlib.suppress(SchedulerApiError):  # it ended in the meantime
                        self.client.post(f"/api/ingest/jobs/{job_id}/cancel", {})
                raise JobWaitTimeoutError(f"job {job_id} still {job['status']} after timeout")
            self._sleep(self._poll)


def _executor(ctx: RunContext) -> ApiExecutor:
    executor = ctx.executor
    if not isinstance(executor, ApiExecutor):  # pragma: no cover - wiring error
        raise TypeError("api actions need an ApiExecutor")
    return executor


def _members(ex: ApiExecutor) -> MembersResolver:
    """Reads a stored universe's members on a day from the API."""

    def members(universe_id: str, day: Any) -> list[str]:
        view = ex.client.get(f"/api/universes/{universe_id}/members", {"as_of": day.isoformat()})
        return [str(t) for t in view["tickers"]]

    return members


def _with_reason(ctx: RunContext, body: dict[str, Any]) -> dict[str, Any]:
    """``body`` with the reason its audit row keeps. This process may sign in
    with an admin's own token, and the API refuses a person's data change
    without one (REQ-QUAL-LIFT-2)."""
    return {**body, "reason": f"scheduled job {ctx.spec.name}"}


def _run_job(
    ex: ApiExecutor,
    start_path: str,
    body: dict[str, Any],
    result_path: str,
    *,
    cancel_after: float | None = None,
) -> tuple[str, str, str | None, dict[str, Any] | None]:
    started = ex.start_job(start_path, body)
    job_id = started["job_id"]
    result = None
    try:
        final = ex.wait_for_job(job_id, cancel_after=cancel_after)
        if final["status"] == "succeeded":
            result = ex.ask_about(job_id, result_path.format(job_id=job_id))
    except JobLeftRunning as exc:
        exc.resume = started
        raise
    if final["status"] == "failed" and final.get("result"):
        # nothing crashed: the work ended with nothing done and says so
        return job_id, "failed", final.get("error"), final["result"]
    # the scheduler is an admin caller: a crash's raw error classifies it
    return job_id, final["status"], final.get("error_detail") or final.get("error"), result


@API_ACTIONS.register("ingest_prices")
def api_ingest_prices(ctx: RunContext) -> JobOutcome:
    ex = _executor(ctx)
    universe = ingest_universe(ctx, _members(ex), watched=True)
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, universe, {})
    if closed is not None:
        return closed
    since, until = ingest_window(ctx)
    body = {
        "kind": "prices",
        "source": price_source(ctx),
        "tickers": universe,
        "since": since,
        "until": until,
    }
    job_id, status, error, result = _run_job(
        ex,
        "/api/ingest/runs",
        _with_reason(ctx, body),
        "/api/ingest/jobs/{job_id}/result",
        cancel_after=cancel_after(ctx),
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("ingest_metadata")
def api_ingest_metadata(ctx: RunContext) -> JobOutcome:
    ex = _executor(ctx)
    universe = ingest_universe(ctx, _members(ex))
    if not universe:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, universe, {})
    if closed is not None:
        return closed
    body = metadata_request(ctx, universe)
    job_id, status, error, result = _run_job(
        ex,
        "/api/ingest/runs",
        _with_reason(ctx, body),
        "/api/ingest/jobs/{job_id}/result",
        cancel_after=cancel_after(ctx),
    )
    outcome = ingest_job_outcome(status, error, result, job_id)
    return metadata_outcome(ctx, outcome, (result or {}).get("events_unread") or [])


@API_ACTIONS.register("ingest_borrow")
def api_ingest_borrow(ctx: RunContext) -> JobOutcome:
    """IBKR's short stock files into ``borrow_rates`` through the API (a
    lake writer). Skipped while no IB Gateway is configured."""
    markets = borrow_markets(ctx)
    if markets is None:
        return no_gateways()
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, {"kind": "borrow", "markets": markets}),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("ingest_funds")
def api_ingest_funds(ctx: RunContext) -> JobOutcome:
    """The holdings list of every held fund through the API (a lake writer,
    REQ-BOOKS-LT-8). The API finds the funds, this process never asks."""
    body = fund_lists_body(ctx)
    if body is None:
        return no_fund_lists()
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, body),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("stream_final")
def api_stream_final(ctx: RunContext) -> JobOutcome:
    """The vendor's final minutes for the days the stream wrote, through
    the API (a lake writer, REQ-LEAD-LIVE-11)."""
    body = stream_final_body(ctx)
    if body is None:
        return stream_off()
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, body),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("ingest_fx")
def api_ingest_fx(ctx: RunContext) -> JobOutcome:
    """The exchange rates the portfolios need through the API (a lake
    writer, REQ-BOOKS-FX-6). The API finds the pairs, this process never
    asks."""
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, fx_body(ctx)),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("estimates_refresh")
def api_estimates_refresh(ctx: RunContext) -> JobOutcome:
    """The analyst estimates of the index stocks due this week through the
    API (a lake writer, REQ-LEAD-HIST-6). The API picks the names."""
    body = estimates_body(ctx)
    if body is None:
        return no_estimates()
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, body),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("options_chain_snapshot")
def api_options_chain_snapshot(ctx: RunContext) -> JobOutcome:
    """The day's option chains of every held and watched underlying (ADV3)
    through the API (a lake writer)."""
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/runs",
        _with_reason(ctx, options_snapshot_body(ctx)),
        "/api/ingest/jobs/{job_id}/result",
    )
    return ingest_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("tick")
def api_tick(ctx: RunContext) -> JobOutcome:
    ex = _executor(ctx)
    universe = job_universe(ctx, _members(ex))
    names = list(dict.fromkeys([*universe, *own_list_names(ctx, _members(ex))]))
    if not names:
        return JobOutcome("skipped", {"reason": "empty_universe"})
    closed = closed_day_outcome(ctx, names, {})
    if closed is not None:
        return closed
    body = {
        "as_of": ctx.fire.as_of.isoformat(),
        "tickers": universe,
        "scoped": job_is_scoped(ctx),
        "bars_due_at": ctx.fire.scheduled_for.isoformat(),
        "dry_run": bool(ctx.params.get("dry_run", False)),
        "reason": f"scheduled job {ctx.spec.name}",
    }
    job_id, status, error, result = _run_job(
        ex, "/api/ticks", body, "/api/ticks/jobs/{job_id}/result"
    )
    return tick_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("health")
def api_health(ctx: RunContext) -> JobOutcome:
    ex = _executor(ctx)
    view = ex.client.post("/api/health/run", {"tickers": job_universe(ctx, _members(ex))})
    return health_view_outcome(ctx, view)


@API_ACTIONS.register("offsite_backup")
def api_offsite_backup(ctx: RunContext) -> JobOutcome:
    """Backup files only: runs here on every backend."""
    from stonks.scheduling.local import offsite_backup_action

    return offsite_backup_action(ctx)


@API_ACTIONS.register("restore_drill")
def api_restore_drill(ctx: RunContext) -> JobOutcome:
    """A scratch restore: runs here on every backend."""
    from stonks.scheduling.local import restore_drill_action

    return restore_drill_action(ctx)


@API_ACTIONS.register("speed_check")
def api_speed_check(ctx: RunContext) -> JobOutcome:
    """The lab worker's newest snapshot: the lake files are the server's."""
    from stonks.scheduling.local import speed_check_action

    return speed_check_action(ctx)


@API_ACTIONS.register("report")
def api_report(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import report_action

    return report_action(ctx)


@API_ACTIONS.register("backup")
def api_backup(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it takes the backup (``POST /api/backups``)."""
    job_id, status, error, result = _run_job(
        _executor(ctx), "/api/backups", _with_reason(ctx, {}), "/api/backups/jobs/{job_id}/result"
    )
    return backup_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("price_alerts")
def api_price_alerts(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it checks the rules
    (``POST /api/price-alerts/evaluate``)."""
    from stonks.app.price_alerts import intraday_check_off

    body: dict[str, Any] = {"as_of": ctx.fire.as_of.isoformat()}
    if ctx.params.get("intraday"):
        if off := intraday_check_off(ctx.settings):
            return JobOutcome("skipped", {"reason": off})
        body["intraday"] = True
    view = _executor(ctx).client.post("/api/price-alerts/evaluate", body)
    if view.get("skipped"):
        return JobOutcome("skipped", {"reason": view["skipped"]})
    keys = ("rules", "checked", "fired", "published", "skipped_no_price", "flagged_no_price")
    return JobOutcome("succeeded", {k: view.get(k) for k in keys})


@API_ACTIONS.register("plans")
def api_plans(ctx: RunContext) -> JobOutcome:
    """The server holds the lake and the order path, so it works the plans
    (``POST /api/plans/run``)."""
    view = _executor(ctx).client.post("/api/plans/run", {"as_of": ctx.fire.as_of.isoformat()})
    keys = ("plans", "worked", "skipped", "missed", "waiting", "failed")
    return JobOutcome("succeeded", {k: view.get(k) for k in keys})


@API_ACTIONS.register("futures_roll")
def api_futures_roll(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it works the books (``POST /api/futures/run``)."""
    from stonks.scheduling.local import futures_outcome

    view = _executor(ctx).client.post("/api/futures/run", {"as_of": ctx.fire.as_of.isoformat()})
    if not view.get("books") and not view.get("alerts_sent"):
        return JobOutcome("skipped", {"reason": "no paper futures book"})
    keys = ("books", "rolled", "closed", "failed", "broken", "alerts_sent")
    return futures_outcome({k: view.get(k) for k in keys})


@API_ACTIONS.register("record_timestamps")
def api_record_timestamps(ctx: RunContext) -> JobOutcome:
    """Outside timestamps of sealed records (REQ-LEAD-SEAL-4). State only,
    so it runs here like in every backend."""
    from stonks.scheduling.local import record_timestamps_outcome

    return record_timestamps_outcome(ctx.settings)


@API_ACTIONS.register("record_updates")
def api_record_updates(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it writes the public records again
    (``POST /api/health/public-records/run``)."""
    from stonks.scheduling.local import record_updates_outcome

    return record_updates_outcome(_executor(ctx).client.post("/api/health/public-records/run", {}))


@API_ACTIONS.register("exchange_checks")
def api_exchange_checks(ctx: RunContext) -> JobOutcome:
    """Crypto exchange keys and the EU register (REQ-LEAD-COIN-7, -9).
    State only, so it runs here like in every backend."""
    from stonks.scheduling.local import exchange_checks_outcome

    return exchange_checks_outcome(ctx.settings, ctx.now)


@API_ACTIONS.register("account_cleanup")
def api_account_cleanup(ctx: RunContext) -> JobOutcome:
    """Open sign-up housekeeping. State only (SQLite takes several writers),
    so it runs here like in every backend."""
    from stonks.signup.cleanup import run_cleanup

    return cleanup_outcome(run_cleanup(ctx.settings))


@API_ACTIONS.register("retention")
def api_retention(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it applies the retention table
    (``POST /api/ops/retention``)."""
    if not ctx.settings.retention.enabled:
        return JobOutcome("skipped", {"reason": "[retention] enabled = false"})
    view = _executor(ctx).client.post("/api/ops/retention", _with_reason(ctx, {"dry_run": False}))
    return retention_outcome(view)


@API_ACTIONS.register("api_housekeeping")
def api_api_housekeeping(ctx: RunContext) -> JobOutcome:
    """State only (SQLite takes several writers), so it runs here like in
    every backend."""
    from stonks.app.housekeeping import run_api_housekeeping

    return JobOutcome("succeeded", run_api_housekeeping(ctx.settings))


@API_ACTIONS.register("notification_digest")
def api_notification_digest(ctx: RunContext) -> JobOutcome:
    """State only, so it runs here like in every backend."""
    from stonks.scheduling.local import notification_digest_action

    return notification_digest_action(ctx)


@API_ACTIONS.register("screen_alerts")
def api_screen_alerts(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it runs the screens
    (``POST /api/screener/alerts/evaluate``)."""
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/screener/alerts/evaluate",
        {"as_of": ctx.fire.as_of.isoformat()},
        "/api/screener/alerts/runs/{job_id}/result",
    )
    if status != "succeeded":
        return JobOutcome("failed", {"job_id": job_id, "status": status, "error": error})
    keys = ("alerts", "ran", "baselines", "fired", "published", "failed")
    return JobOutcome("succeeded", {k: (result or {}).get(k) for k in keys})


@API_ACTIONS.register("price_check")
def api_price_check(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it compares
    (``POST /api/health/price-check/run``)."""
    from stonks.scheduling.local import price_check_outcome

    if not ctx.settings.production.price_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    view = _executor(ctx).client.post(
        "/api/health/price-check/run", {"as_of": ctx.fire.as_of.isoformat()}
    )
    return price_check_outcome(ctx, view)


@API_ACTIONS.register("sample_check")
def api_sample_check(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it samples
    (``POST /api/health/sample-check/run``)."""
    from stonks.scheduling.local import sample_check_outcome

    if not ctx.settings.production.sample_check.enabled:
        return JobOutcome("skipped", {"reason": "disabled"})
    view = _executor(ctx).client.post("/api/health/sample-check/run", {"force": False})
    return sample_check_outcome(ctx, view)


@API_ACTIONS.register("briefings")
def api_briefings(ctx: RunContext) -> JobOutcome:
    """The server runs the assistant, so it writes the research-only
    briefings (``POST /api/assistant/briefings/run``, roadmap 23.8)."""
    view = _executor(ctx).client.post(
        "/api/assistant/briefings/run",
        {"kind": str(ctx.params.get("kind", "pre_open")), "as_of": ctx.fire.as_of.isoformat()},
    )
    return briefing_outcome(view)


@API_ACTIONS.register("assistant_purge")
def api_assistant_purge(ctx: RunContext) -> JobOutcome:
    """The server owns the chats (``POST /api/assistant/admin/purge``)."""
    view = _executor(ctx).client.post("/api/assistant/admin/purge", {})
    return JobOutcome("succeeded", {"purged": int(view.get("purged", 0))})


@API_ACTIONS.register("model_retrain")
def api_model_retrain(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it refits (``POST /api/model-versions/retrain``)."""
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/model-versions/retrain",
        retrain_body(ctx),
        "/api/model-versions/jobs/{job_id}/result",
    )
    return retrain_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("lab_verify")
def api_lab_verify(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it reruns (``POST /api/lab/verify``)."""
    from stonks.scheduling.jobs import verify_body, verify_outcome

    job_id, status, error, result = _run_job(
        _executor(ctx), "/api/lab/verify", verify_body(ctx), "/api/lab/verify/jobs/{job_id}/result"
    )
    if status != "succeeded" or result is None:
        return JobOutcome("failed", {"job_id": job_id, "error": error})
    return verify_outcome(result, job_id)


@API_ACTIONS.register("ideas_recheck")
def api_ideas_recheck(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it checks (``POST /api/ideas/recheck``)."""
    from stonks.scheduling.jobs import recheck_body, recheck_outcome

    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ideas/recheck",
        recheck_body(ctx),
        "/api/ideas/recheck/jobs/{job_id}/result",
    )
    if status != "succeeded" or result is None:
        return JobOutcome("failed", {"job_id": job_id, "error": error})
    return recheck_outcome(result, job_id)


@API_ACTIONS.register("connections_sync")
def api_connections_sync(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import connections_sync_action

    return connections_sync_action(ctx)


@API_ACTIONS.register("broker_health")
def api_broker_health(ctx: RunContext) -> JobOutcome:
    """State DB and the gateway socket only: runs in this process."""
    from stonks.scheduling.local import broker_health_action

    return broker_health_action(ctx)


@API_ACTIONS.register("live_margin")
def api_live_margin(ctx: RunContext) -> JobOutcome:
    """State DB and the gateway only: runs in this process."""
    from stonks.scheduling.local import live_margin_action

    return live_margin_action(ctx)


@API_ACTIONS.register("live_reconcile")
def api_live_reconcile(ctx: RunContext) -> JobOutcome:
    """State DB and the gateway only: runs in this process."""
    from stonks.scheduling.local import live_reconcile_action

    return live_reconcile_action(ctx)


@API_ACTIONS.register("data_plan_reminders")
def api_data_plan_reminders(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import data_plan_reminders_action

    return data_plan_reminders_action(ctx)


@API_ACTIONS.register("controls_review")
def api_controls_review(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import controls_review_action

    return controls_review_action(ctx)


@API_ACTIONS.register("lab_stalls")
def api_lab_stalls(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import lab_stalls_action

    return lab_stalls_action(ctx)


@API_ACTIONS.register("platform_alerts")
def api_platform_alerts(ctx: RunContext) -> JobOutcome:
    """The monitor on loopback and the state DB only: runs in this process."""
    from stonks.scheduling.local import platform_alerts_action

    return platform_alerts_action(ctx)


@API_ACTIONS.register("slo_report")
def api_slo_report(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import slo_report_action

    return slo_report_action(ctx)


@API_ACTIONS.register("pnl_agreement")
def api_pnl_agreement(ctx: RunContext) -> JobOutcome:
    """Reads the state DB and the lake (instrument currencies, FX for fees)
    only: runs in this process."""
    from stonks.scheduling.local import pnl_agreement_action

    return pnl_agreement_action(ctx)


@API_ACTIONS.register("strategy_reviews")
def api_strategy_reviews(ctx: RunContext) -> JobOutcome:
    """State DB only: runs in this process."""
    from stonks.scheduling.local import strategy_reviews_action

    return strategy_reviews_action(ctx)


@API_ACTIONS.register("ibkr_reauth_reminder")
def api_ibkr_reauth_reminder(ctx: RunContext) -> JobOutcome:
    from stonks.scheduling.local import ibkr_reauth_reminder_action

    return ibkr_reauth_reminder_action(ctx)


def ensure_body(ctx: RunContext) -> dict[str, Any]:
    """The ensure request of the ``universes_refresh`` job."""
    start, end = ensure_window(ctx)
    body: dict[str, Any] = {
        "start": start.isoformat(),
        "end": end.isoformat(),
        "interval": str(ctx.params.get("interval", "1d")),
    }
    if ctx.params.get("source"):
        body["source"] = str(ctx.params["source"])
    return body


def ensure_step(status: str, error: str | None, result: Mapping[str, Any] | None) -> dict[str, Any]:
    step: dict[str, Any] = {"ensure": status}
    if result is not None:
        step |= {k: result.get(k) for k in ("tickers_fetched", "tickers_failed", "warnings")}
    if error:
        step["ensure_error"] = error
    return step


@API_ACTIONS.register("universes_refresh")
def api_universes_refresh(ctx: RunContext) -> JobOutcome:
    """Refresh every stored universe, then fetch its members' missing bars
    over the trailing ``ensure_days`` (both as lake-writer jobs in the API)."""
    ex = _executor(ctx)
    results: dict[str, dict[str, Any]] = {}
    for universe in ex.client.get_all("/api/universes"):
        uid = universe["id"]
        _, status, error, result = _run_job(
            ex, f"/api/universes/{uid}/refresh", {}, "/api/universes/refresh/{job_id}/result"
        )
        step: dict[str, Any] = {"refresh": status}
        if error:
            step["refresh_error"] = error
        if result is not None:
            step["members"] = result.get("members")
        if status == "succeeded" and ctx.params.get("ensure", True):
            _, e_status, e_error, e_result = _run_job(
                ex,
                f"/api/universes/{uid}/ensure",
                ensure_body(ctx),
                "/api/universes/ensure/{job_id}/result",
            )
            step |= ensure_step(e_status, e_error, e_result)
        results[uid] = step
    return universes_outcome(results)


# ---- calendars (roadmap 20.7) ----------------------------------------------------


def calendar_refresh_body(ctx: RunContext) -> dict[str, Any]:
    """The ``calendars_refresh`` job's request: the calendars from
    ``days_back`` (default 7) before the fire's date to ``days_ahead``
    (default 35) after it, for the whole market unless ``params.tickers``
    names some, then the upcoming-event notifications."""
    day = ctx.fire.as_of
    body: dict[str, Any] = {
        "start": (day - timedelta(days=int(ctx.params.get("days_back", 7)))).isoformat(),
        "end": (day + timedelta(days=int(ctx.params.get("days_ahead", 35)))).isoformat(),
        "source": str(ctx.params.get("source", "eodhd")),
        "alerts": bool(ctx.params.get("alerts", True)),
    }
    for key in ("tickers", "countries", "kinds", "alert_days"):
        if ctx.params.get(key):
            body[key] = ctx.params[key]
    return body


def calendar_job_outcome(
    status: str, error: str | None, result: Mapping[str, Any] | None, job_id: str
) -> JobOutcome:
    detail: dict[str, Any] = {"job_id": job_id, "job_status": status}
    if error:
        detail["error"] = error
    if result is not None:
        detail |= {
            k: result.get(k) for k in ("run_id", "status", "calendars_ok", "calendars_failed")
        }
        if result.get("alerts"):
            detail["alerts_sent"] = result["alerts"].get("sent")
    ok = status == "succeeded" and (result or {}).get("status") != "error"
    return JobOutcome("succeeded" if ok else "failed", detail)


@API_ACTIONS.register("calendars_refresh")
def api_calendars_refresh(ctx: RunContext) -> JobOutcome:
    """Refresh the event calendars through the API (a lake-writer job)."""
    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/calendars/refresh",
        calendar_refresh_body(ctx),
        "/api/calendars/refresh/{job_id}/result",
    )
    return calendar_job_outcome(status, error, result, job_id)


@API_ACTIONS.register("backfill_topup")
def api_backfill_topup(ctx: RunContext) -> JobOutcome:
    """Top up the backfilled lake through the API's lake writer, so this
    process never opens the lake (docs/runbooks/switch-lake.md)."""
    from stonks.scheduling.jobs import backfill_topup_body, backfill_topup_outcome

    job_id, status, error, result = _run_job(
        _executor(ctx),
        "/api/ingest/backfill/topup",
        _with_reason(ctx, backfill_topup_body(ctx)),
        "/api/ingest/backfill/topup/{job_id}/result",
    )
    return backfill_topup_outcome(status, error, result, job_id)


@API_ACTIONS.register("backfill_refresh")
def api_backfill_refresh(ctx: RunContext) -> JobOutcome:
    """Start the finished backfill inside the app again, so it fetches the
    parts that are due (docs/backfill.md, "Keeping it current"). It runs on
    in the background with its own budget, and its status shows how it goes."""
    from stonks.scheduling.jobs import backfill_refresh_wait

    ex = _executor(ctx)
    wait = backfill_refresh_wait(str(ex.client.get("/api/ingest/backfill/status")["state"]))
    if wait is not None:
        return JobOutcome("skipped", {"reason": wait})
    view = ex.client.post("/api/ingest/backfill/resume", _with_reason(ctx, {}))
    return JobOutcome("succeeded", {"state": view["state"]})


@API_ACTIONS.register("live_submit")
def api_live_submit(ctx: RunContext) -> JobOutcome:
    """Order tickets live in the state DB only, so every backend sends them
    the same way (the lake is not needed)."""
    from stonks.scheduling.local import live_submit_action

    return live_submit_action(ctx)


@API_ACTIONS.register("options_live")
def api_options_live(ctx: RunContext) -> JobOutcome:
    """Live options read the state DB and the broker only (roadmap 17.8)."""
    from stonks.scheduling.local import options_live_action

    return options_live_action(ctx)


@API_ACTIONS.register("options_strategies")
def api_options_strategies(ctx: RunContext) -> JobOutcome:
    """The options strategies that run each day (REQ-LEAD-OPT-1). The
    server holds the lake, so it runs them (``POST
    /api/options/runs/evaluate``)."""
    view = _executor(ctx).client.post(
        "/api/options/runs/evaluate", {"as_of": ctx.fire.as_of.isoformat()}
    )
    if view.get("skipped"):
        return JobOutcome("skipped", {"reason": "no_option_strategies"})
    detail = {k: view.get(k) for k in ("runs", "failed")} | {"strategies": view.get("detail")}
    return JobOutcome("failed" if view.get("failed") else "succeeded", detail)


@API_ACTIONS.register("stop_watch")
def api_stop_watch(ctx: RunContext) -> JobOutcome:
    """The check for entries with no stop reads the state DB and the splits, so every
    backend runs it the same way (REQ-EXEC-DOWN-4)."""
    from stonks.scheduling.local import stop_watch_action

    return stop_watch_action(ctx)


@API_ACTIONS.register("halt_cancels")
def api_halt_cancels(ctx: RunContext) -> JobOutcome:
    """The kill switch's queued cancels live in the state DB and go to the
    broker, so every backend sends them the same way (REQ-EXEC-HALT-10)."""
    from stonks.scheduling.local import halt_cancels_action

    return halt_cancels_action(ctx)


@API_ACTIONS.register("algo_slices")
def api_algo_slices(ctx: RunContext) -> JobOutcome:
    """Child slices of parent orders live in the state DB and at the
    broker, so every backend works them the same way (roadmap 23.16)."""
    from stonks.scheduling.local import algo_slices_action

    return algo_slices_action(ctx)


@API_ACTIONS.register("live_stops")
def api_live_stops(ctx: RunContext) -> JobOutcome:
    """Protective stops live in the state DB and at the broker, so every
    backend syncs them the same way (the lake only for the ATR and splits, read only)."""
    from stonks.scheduling.local import live_stops_action

    return live_stops_action(ctx)


@API_ACTIONS.register("live_gate_days")
def api_live_gate_days(ctx: RunContext) -> JobOutcome:
    """Gate metrics read and write the state DB, so they are recorded here.
    The server holds the lake, so it stores the real-money records
    (``POST /api/health/real-money-records/run``)."""
    from stonks.production.live.record import real_money_portfolios
    from stonks.scheduling.local import live_gate_days_outcome
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

    def record(day: date) -> int:
        with SqliteState(ctx.settings.state.path) as state:
            if not real_money_portfolios(state):
                return 0
        view = _executor(ctx).post_and_wait(
            "/api/health/real-money-records/run", {"as_of": day.isoformat()}, key=ctx.run_id
        )
        return int(view["recorded"])

    return live_gate_days_outcome(
        ctx, lambda: DuckDBLake(ctx.settings.lake.path, read_only=True), record
    )


@API_ACTIONS.register("trial_reruns")
def api_trial_reruns(ctx: RunContext) -> JobOutcome:
    """The server holds the lake, so it reruns the strategies on trial
    (``POST /api/health/trial-reruns/run``)."""
    from stonks.scheduling.local import trial_reruns_outcome

    return trial_reruns_outcome(
        _executor(ctx).post_and_wait(
            "/api/health/trial-reruns/run",
            {"as_of": ctx.fire.as_of.isoformat()},
            key=ctx.run_id,
        )
    )


@API_ACTIONS.register("engine_start")
def api_engine_start_action(ctx: RunContext) -> JobOutcome:
    """The engine is its own process, controlled through files next to the
    state DB, so every backend starts it the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_start_job

    return engine_start_job(ctx)


@API_ACTIONS.register("engine_stop")
def api_engine_stop_action(ctx: RunContext) -> JobOutcome:
    """Every backend stops the engine the same way (roadmap 21.2.5)."""
    from stonks.scheduling.jobs import engine_stop_job

    return engine_stop_job(ctx)
