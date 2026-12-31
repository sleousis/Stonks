"""Scheduled job specs, the executor seam and action registries (roadmap 12.2).

A :class:`JobSpec` is a named action plus its trigger and policies, built
from ``[scheduler.jobs]`` by :func:`build_job_specs`. The scheduler hands
each due run to a :class:`JobExecutor`, which decides *where* the action
runs:

- ``api`` (:mod:`stonks.scheduling.api_backend`): through the running REST
  API's job routes, so the scheduler process never opens the lake;
- ``in_process`` (:mod:`stonks.scheduling.in_process`): on the JobRunner
  inside ``stonks serve``;
- ``local`` (:mod:`stonks.scheduling.local`): in the scheduler's own
  process, opening the stores like the CLI does.

Each backend keeps an :class:`ActionRegistry` of the actions it can run,
keyed by name; adding a job kind is one ``@registry.register``. The
scheduler never knows what an action does, and an action never knows how
it was triggered.

Actions return ``failed`` (rather than raising) when they already sent
their own alert, so the scheduler doesn't alert twice; an exception means
the scheduler alerts.
"""

from __future__ import annotations

import math
import os
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from stonks.ingest.run_errors import OUTAGE_MESSAGE
from stonks.logging import get_logger
from stonks.scheduling.calendar import universe_trades_on
from stonks.scheduling.config import (
    GENERAL_LANE,
    REPEATABLE_ACTIONS,
    TRADING_LANE,
    CatchUpPolicy,
    DailyTriggerConfig,
    IntervalTriggerConfig,
    SchedulerConfig,
    SessionTriggerConfig,
)
from stonks.scheduling.triggers import (
    DailyTrigger,
    Fire,
    IntervalTrigger,
    SessionTrigger,
    Trigger,
)

if TYPE_CHECKING:
    from stonks.config import Settings
    from stonks.notify import Notifier

#: The actor recorded on every scheduled run (see docs/design/accounts-and-modes.md).
SCHEDULER_ACTOR = "service:scheduler"

#: What an update that stopped because the provider did not answer adds to
#: its run's detail. The scheduler keeps asking on it (``retry_outages``).
OUTAGE_DETAIL: dict[str, Any] = {"outage": True, "error": OUTAGE_MESSAGE}

_log = get_logger("stonks.scheduling.jobs")

JobRunStatus = Literal["succeeded", "skipped", "failed"]


@dataclass(frozen=True)
class JobSpec:
    name: str
    action: str
    trigger: Trigger
    params: Mapping[str, Any] = field(default_factory=dict)
    deadline: timedelta | None = None
    catch_up: CatchUpPolicy = "latest"
    ping_url: str | None = None
    #: Tries after a failed one (idempotent jobs only, REQ-OPS-SCHED-18).
    retries: int = 0
    #: Keep trying after ``retries`` while the data provider does not answer,
    #: until the deadline (REQ-OPS-SCHED-18).
    retry_outages: bool = False
    #: The job's own time limit; the scheduler uses the shorter of this and
    #: ``[scheduler].job_timeout_minutes`` (REQ-OPS-SCHED-19).
    timeout: timedelta | None = None
    #: The scheduler lane the job runs on. Trading jobs run on ``trading``,
    #: a lane research and maintenance jobs never share (REQ-OPS-SCHED-20).
    lane: str = "general"
    #: A run that ended with its process starts again at the next start
    #: (REQ-OPS-SCHED-24). Otherwise it is reported.
    repeat_interrupted: bool = False
    #: A run later than this is skipped (REQ-OPS-SCHED-25).
    late_grace: timedelta | None = None


@dataclass(frozen=True)
class RunContext:
    spec: JobSpec
    fire: Fire
    run_id: str
    now: datetime
    settings: Settings
    notifier: Notifier
    #: The executor running this action (backends reach their client here).
    executor: JobExecutor | None = None
    #: On a retry: the only tickers the last try could not read
    #: (:attr:`JobOutcome.retry_tickers`). Empty: all of them.
    retry_tickers: tuple[str, ...] = ()
    #: What this run had done when a restart paused it
    #: (:attr:`RunPausedForRestart.resume`), or what the last try left at
    #: work (:attr:`JobOutcome.resume`). Empty on a normal start.
    resume: Mapping[str, Any] = field(default_factory=dict)
    #: Stores a new ``resume`` with the run, for a process that ends before
    #: the run does.
    keep: Callable[[Mapping[str, Any]], None] = lambda resume: None

    @property
    def params(self) -> Mapping[str, Any]:
        return self.spec.params


@dataclass(frozen=True)
class JobOutcome:
    status: JobRunStatus
    detail: dict[str, Any] = field(default_factory=dict)
    #: The action already alerted (the tick and health notify on their own).
    alerted: bool = False
    #: What a retry asks for again. Never stored or sent, as it can name
    #: what somebody holds.
    retry_tickers: tuple[str, ...] = ()
    #: What a retry needs to go on from here instead of starting over,
    #: handed back as :attr:`RunContext.resume`. Never stored.
    resume: Mapping[str, Any] = field(default_factory=dict)


JobAction = Callable[[RunContext], JobOutcome]


class JobParkedForRestart(RuntimeError):
    """The job a scheduled run waited for stopped at a safe point because the
    app prepares to restart; it continues by itself after the start
    (docs/design/auto-deploy.md section 12). The run is recorded skipped."""

    def __init__(self, job_id: str) -> None:
        super().__init__(f"job {job_id} paused for a restart and continues after it")
        self.job_id = job_id


class RunPausedForRestart(RuntimeError):
    """The run cannot go on while the app prepares to restart: the job it
    needs next is held until then. Nothing of the run is at work, so it gives
    way and the scheduler starts it again afterwards (REQ-OPS-CD-68).
    ``resume`` is what the action needs to go on from here (JSON), handed
    back as :attr:`RunContext.resume`."""

    def __init__(self, resume: Mapping[str, Any] | None = None) -> None:
        super().__init__("paused for a restart, starts again after it")
        self.resume = dict(resume or {})


class JobLeftRunning(TimeoutError):
    """The run gave up on a job that may still be at work elsewhere. The try
    failed, and a retry waits for that same job (``resume``) before it asks
    for the work again."""

    def __init__(self, message: str, job_id: str, resume: Mapping[str, Any] | None = None) -> None:
        super().__init__(message)
        self.job_id = job_id
        self.resume = dict(resume or {})


class UnknownActionError(KeyError):
    pass


class ActionRegistry:
    """Actions one backend can run, by name."""

    def __init__(self, backend: str) -> None:
        self.backend = backend
        self._actions: dict[str, JobAction] = {}

    def register(self, name: str) -> Callable[[JobAction], JobAction]:
        def deco(fn: JobAction) -> JobAction:
            self._actions[name] = fn
            return fn

        return deco

    def get(self, name: str) -> JobAction:
        try:
            return self._actions[name]
        except KeyError:
            raise UnknownActionError(
                f"the {self.backend} backend has no action {name!r}; "
                f"registered: {sorted(self._actions)}"
            ) from None

    def names(self) -> list[str]:
        return sorted(self._actions)


class JobExecutor(ABC):
    """Where a due run's action executes. ``execute`` may raise: the
    scheduler records the run as failed and alerts."""

    backend: str
    #: Whether the scheduler may run its lanes side by side. True when the
    #: lake writes of the actions are serialized elsewhere (the app's
    #: ``lake_write`` job lane). The ``local`` backend writes the lake from
    #: the scheduler process itself, so it keeps one lane.
    concurrent_lanes: bool = True

    @abstractmethod
    def actions(self) -> set[str]: ...

    @abstractmethod
    def execute(self, ctx: RunContext) -> JobOutcome: ...

    def close(self) -> None:  # noqa: B027 - optional hook
        """Release clients or connections (called when the scheduler stops)."""

    def bind_stop(self, stop: threading.Event) -> None:  # noqa: B027 - optional hook
        """The scheduler's stop event, for executors that wait on jobs."""

    def recover(self, settings: Any) -> None:  # noqa: B027 - optional hook
        """Called once when the scheduler starts, holding its instance lock:
        clean up after an executor of this kind that died mid-run."""


# ---- helpers shared by the backends ------------------------------------------------


#: ``(universe_id, day) -> members``: how a backend reads a stored
#: universe's members (the API, the app services, or the lake).
MembersResolver = Callable[[str, date], list[str]]


def job_is_scoped(ctx: RunContext) -> bool:
    """A job with its own ``params.tickers`` (e.g. a crypto-only tick)
    covers only those tickers: its tick must leave other holdings alone."""
    return bool(ctx.params.get("tickers"))


def job_universe(ctx: RunContext, members: MembersResolver | None = None) -> list[str]:
    """``params.tickers``, else ``[production].universe``. A universe id
    there is resolved on the fire's date through ``members``; without a
    resolver, or when it fails (the universe was never refreshed), the
    job has no tickers and skips."""
    tickers = ctx.params.get("tickers")
    if tickers:
        return [str(t) for t in tickers]
    configured = ctx.settings.production.universe
    if not isinstance(configured, str):
        return list(configured)
    if members is None:
        return []
    try:
        return list(members(configured, ctx.fire.as_of))
    except Exception as exc:  # a missing universe means nothing to trade today
        _log.warning(
            "scheduler.universe_unresolved",
            universe_id=configured,
            error=f"{type(exc).__name__}: {exc}",
        )
        return []


def own_list_names(ctx: RunContext, members: MembersResolver | None = None) -> list[str]:
    """The members, on the fire's date, of the stored universes that
    strategies choose from themselves (REQ-FLOW-BLOCK-20). A universe that
    cannot be read is logged and left out: the tick then reports its
    strategies as not scored. A job with its own ``params.tickers`` adds
    none."""
    from pathlib import Path

    from stonks.production.own_lists import own_universe_ids
    from stonks.store.state import SqliteState

    path = Path(ctx.settings.state.path)
    if members is None or job_is_scoped(ctx) or not path.exists():
        return []
    found: list[str] = []
    try:
        with SqliteState(path) as state:
            named = own_universe_ids(state)
    except Exception as exc:  # the rest of the job still runs
        _log.warning("scheduler.own_lists_unreadable", error=f"{type(exc).__name__}: {exc}")
        return []
    for universe_id in named:
        try:
            found += members(universe_id, ctx.fire.as_of)
        except Exception as exc:
            _log.warning(
                "scheduler.universe_unresolved",
                universe_id=universe_id,
                error=f"{type(exc).__name__}: {exc}",
            )
    return list(dict.fromkeys(found))


def ingest_universe(
    ctx: RunContext, members: MembersResolver | None = None, *, watched: bool = False
) -> list[str]:
    """What a daily ingest covers: the job's universe, the stored universes
    strategies choose from themselves, then every ticker
    held in a portfolio and, with ``watched``, the ones people set a price
    alert on or keep on a watchlist (at most ``params.max_watched``, see
    :mod:`stonks.scheduling.followed`). A job with its own
    ``params.tickers`` covers only those."""
    from stonks.scheduling.followed import MAX_WATCHED, with_followed

    universe = job_universe(ctx, members)
    if job_is_scoped(ctx):
        return universe
    universe = list(dict.fromkeys([*universe, *own_list_names(ctx, members)]))
    settings = ctx.settings
    return with_followed(
        universe,
        settings.state.path,
        ctx.fire.as_of,
        limit=settings.ingest.requests.max_tickers,
        max_watched=int(ctx.params.get("max_watched", MAX_WATCHED)) if watched else 0,
    )


def ensure_window(ctx: RunContext) -> tuple[date, date]:
    """The trailing window the ``universes_refresh`` job fills
    (``params.ensure_days``, default 10) up to the fire's date."""
    days = int(ctx.params.get("ensure_days", 10))
    return ctx.fire.as_of - timedelta(days=days), ctx.fire.as_of


def no_gateways() -> JobOutcome:
    """The outcome of a job that needs an IB Gateway while none is set."""
    return JobOutcome("skipped", {"reason": "no_gateways"})


def borrow_markets(ctx: RunContext) -> list[str] | None:
    """The markets the ``ingest_borrow`` job pulls (``params.markets``, else
    ``[sources.ibkr_borrow] markets``), or ``None`` while no IB Gateway is
    configured: only a book at IBKR reads borrow rates (roadmap 19.14)."""
    from stonks.ingest.sources.ibkr_borrow import resolve_markets

    if not ctx.settings.brokers.ibkr.gateways:
        return None
    raw = ctx.params.get("markets")
    wanted = [raw] if isinstance(raw, str) else list(raw or [])
    return resolve_markets(wanted, ctx.settings.sources.ibkr_borrow.markets)


def fund_lists_body(ctx: RunContext) -> dict[str, Any] | None:
    """The ``ingest_funds`` job's ingest request (REQ-BOOKS-LT-8). It names no
    ticker: the funds people hold are found where the ingest runs. ``None``
    on the free EODHD plan, which serves no holdings lists."""
    source = str(ctx.params.get("source", "eodhd"))
    if source == "eodhd" and ctx.settings.ensure.plans.get("eodhd", "free") == "free":
        return None
    return {"kind": "funds", "source": source}


def estimates_body(ctx: RunContext) -> dict[str, Any] | None:
    """The ``estimates_refresh`` job's ingest request (REQ-LEAD-HIST-6). It
    names no ticker: the index stocks due are picked where the ingest runs.
    ``None`` on the free EODHD plan, which serves no estimates."""
    source = str(ctx.params.get("source", "eodhd"))
    if source == "eodhd" and ctx.settings.ensure.plans.get("eodhd", "free") == "free":
        return None
    return {"kind": "estimates", "source": source}


def no_estimates() -> JobOutcome:
    return JobOutcome("skipped", {"reason": "plan_has_no_estimates"})


def no_fund_lists() -> JobOutcome:
    return JobOutcome("skipped", {"reason": "plan_has_no_fund_lists"})


def stream_final_body(ctx: RunContext) -> dict[str, Any] | None:
    """The ``stream_final`` job's ingest request (REQ-LEAD-LIVE-11): the
    vendor's final minutes for every day the stream wrote. ``None`` while
    live prices are off or their source has no key, so nothing streamed."""
    from stonks.ingest.sources.registry import source_ready

    cfg = ctx.settings.streaming
    source = str(ctx.params.get("source") or cfg.backfill_source)
    if not cfg.enabled or not source_ready(source, ctx.settings.sources):
        return None
    return {"kind": "stream_final", "source": source}


def stream_off() -> JobOutcome:
    return JobOutcome("skipped", {"reason": "stream_off"})


def fx_body(ctx: RunContext) -> dict[str, Any]:
    """The ``ingest_fx`` job's ingest request (REQ-BOOKS-FX-6). It names no
    pair: what the portfolios need is found where the ingest runs."""
    return {"kind": "fx", "source": str(ctx.params.get("source", "eodhd"))}


def options_snapshot_body(ctx: RunContext) -> dict[str, Any]:
    """The ``options_chain_snapshot`` job's ingest request: the session's
    chains (forward only, ADV2) of ``params.tickers``, or of every held and
    watched underlying when none are named (ADV3)."""
    day = ctx.fire.as_of.isoformat()
    body: dict[str, Any] = {
        "kind": "options",
        "source": str(ctx.params.get("source", "eodhd")),
        "since": day,
        "until": day,
    }
    if ctx.params.get("tickers"):
        body["tickers"] = list(ctx.params["tickers"])
    return body


def universes_outcome(results: Mapping[str, Mapping[str, Any]]) -> JobOutcome:
    """The ``universes_refresh`` outcome from each universe's step results
    (``refresh`` / ``ensure`` statuses): failed when any step failed."""
    if not results:
        return JobOutcome("skipped", {"reason": "no_universes"})
    failed = sorted(
        uid
        for uid, r in results.items()
        if r.get("refresh") != "succeeded" or r.get("ensure", "succeeded") != "succeeded"
    )
    detail = {"universes": dict(results), "failed": failed}
    return JobOutcome("failed" if failed else "succeeded", detail)


def retrain_body(ctx: RunContext) -> dict[str, Any]:
    """The ``model_retrain`` request (``app.model_versions.RetrainRequest``):
    the fire's date, plus ``params.strategy_ids``, ``force`` and ``tickers``."""
    body: dict[str, Any] = {"as_of": ctx.fire.as_of.isoformat()}
    for key in ("strategy_ids", "tickers"):
        if ctx.params.get(key):
            body[key] = [str(v) for v in ctx.params[key]]
    if ctx.params.get("force"):
        body["force"] = True
    return body


def verify_body(ctx: RunContext) -> dict[str, Any]:
    """The ``lab_verify`` request (``app.lab_verify.VerifyRequest``): alert
    on a move and take the missing kept snapshots (REQ-LAB-REPRO-9), plus
    ``params.targets`` and ``tolerance``."""
    body: dict[str, Any] = {"alert": True, "take_missing_snapshots": True}
    if ctx.params.get("targets"):
        body["targets"] = [str(v) for v in ctx.params["targets"]]
    if ctx.params.get("tolerance") is not None:
        body["tolerance"] = float(ctx.params["tolerance"])
    return body


def verify_outcome(result: Mapping[str, Any], job_id: str | None = None) -> JobOutcome:
    """A verify result (``VerifyResultView`` as JSON): failed when a result
    moved (the alert went out), skipped when nothing was checked."""
    detail = {k: result.get(k) for k in ("checked", "moved", "alerted") if k in result}
    if job_id is not None:
        detail["job_id"] = job_id
    if not result.get("checked"):
        return JobOutcome("skipped", {**detail, "reason": "nothing_to_verify"})
    if result.get("moved"):
        return JobOutcome("failed", detail)
    return JobOutcome("succeeded", detail)


def recheck_body(ctx: RunContext) -> dict[str, Any]:
    """The ``ideas_recheck`` request (``app.ideas_recheck.RecheckRequest``):
    alert on a move, plus ``params.every_days`` and ``tolerance``."""
    body: dict[str, Any] = {"alert": True}
    if ctx.params.get("every_days") is not None:
        body["every_days"] = int(ctx.params["every_days"])
    if ctx.params.get("tolerance") is not None:
        body["tolerance"] = float(ctx.params["tolerance"])
    return body


def recheck_outcome(result: Mapping[str, Any], job_id: str | None = None) -> JobOutcome:
    """A recheck result (``RecheckResultView`` as JSON): failed when no due
    idea could run, skipped when none was due. One idea that could not run
    is tried again next week, and a moved result is news, not a failure:
    its alert went out and its entry says what changed."""
    keys = ("checked", "moved", "failed", "not_due", "no_result", "alerted")
    detail = {k: result.get(k) for k in keys if k in result}
    if job_id is not None:
        detail["job_id"] = job_id
    if result.get("failed") and not result.get("checked"):
        return JobOutcome("failed", detail)
    if not result.get("checked"):
        reason = "nothing_due" if result.get("not_due") else "no_stored_results"
        return JobOutcome("skipped", {**detail, "reason": reason})
    return JobOutcome("succeeded", detail)


def retrain_outcome(result: Mapping[str, Any], job_id: str | None = None) -> JobOutcome:
    """A retrain result (``RetrainResultView`` as JSON): failed when a fit
    failed, skipped when nothing needed a refit."""
    detail = {k: result.get(k) for k in ("as_of", "candidates", "failed", "skipped") if k in result}
    if job_id is not None:
        detail["job_id"] = job_id
    if result.get("failed"):
        return JobOutcome("failed", detail)
    if not result.get("candidates"):
        return JobOutcome("skipped", {**detail, "reason": "nothing_to_retrain"})
    return JobOutcome("succeeded", detail)


def closed_day_outcome(
    ctx: RunContext, universe: list[str], asset_classes: Mapping[str, str]
) -> JobOutcome | None:
    """A ``skipped`` outcome when no instrument in the universe trades on
    the fire's date (``skip_closed_days = false`` in params disables it).
    With ``asset_classes`` empty, calendars follow the ticker suffixes."""
    if not ctx.params.get("skip_closed_days", True):
        return None
    if universe_trades_on(universe, ctx.fire.as_of, asset_classes):
        return None
    return JobOutcome("skipped", {"reason": "market_closed", "as_of": ctx.fire.as_of.isoformat()})


# ---- the intraday engine (roadmap 21.2.5) ------------------------------------------


def engine_launcher() -> Any:
    """The launcher ``engine_start`` uses (tests swap it for a fake): the
    app's own with ``[engine] run_in_app`` inside ``stonks serve``, else a
    detached process."""
    from stonks.engine.control import SubprocessLauncher, hosted_launcher

    return hosted_launcher() or SubprocessLauncher()


def _engine_control(ctx: RunContext) -> Any:
    from stonks.engine.control import EngineControl
    from stonks.engine.settings import control_dir_for

    return EngineControl(control_dir_for(ctx.settings.engine, ctx.settings.state.path))


#: The actor of the engine requests the scheduler makes.
SCHEDULER_ACTOR = "service:scheduler"


def _recent_engine_crashes(ctx: RunContext) -> int:
    """Live engine runs that crashed inside ``[engine] crash_window_minutes``.
    An unreadable state DB counts none: the engine checks again itself."""
    from stonks.engine.crash_guard import recent_crashes
    from stonks.store.state import SqliteState

    window = timedelta(minutes=ctx.settings.engine.crash_window_minutes)
    if not Path(ctx.settings.state.path).exists():
        return 0
    try:
        with SqliteState(ctx.settings.state.path) as state:
            return recent_crashes(state, datetime.now(UTC), window)
    except Exception as exc:
        _log.warning("engine.crash_count_failed", error=str(exc))
        return 0


def _engine_history(ctx: RunContext, kind: Any, reason: str) -> None:
    """Write the scheduler's start or stop request to the engine history
    (REQ-ADV-IMON-12). Never raises: the request goes on."""
    from stonks.engine.history import EngineHistory
    from stonks.store.state import SqliteState

    if not Path(ctx.settings.state.path).exists():
        return
    try:
        with SqliteState(ctx.settings.state.path) as state:
            EngineHistory(state).record(
                kind, actor=SCHEDULER_ACTOR, reason=reason, details={"job": ctx.spec.name}
            )
    except Exception as exc:
        _log.warning("engine.history_failed", kind=kind, error=str(exc))


def _engine_config_problem(ctx: RunContext) -> str | None:
    """Why the engine would refuse its books (REQ-ADV-ENGINE-12), so the
    job fails with the reason instead of starting a process that exits."""
    from stonks.engine.book_checks import config_problem
    from stonks.store.state import SqliteState

    if not Path(ctx.settings.state.path).exists():
        return None
    try:
        with SqliteState(ctx.settings.state.path) as state:
            return config_problem(ctx.settings, state)
    except Exception as exc:  # a busy state DB: the engine checks again itself
        _log.warning("engine.config_check_failed", error=str(exc))
        return None


def engine_start_job(ctx: RunContext) -> JobOutcome:
    """Start the engine for the fire's session, before the open. Skips while
    ``[engine]`` or live prices are off, without books, on a closed day, and
    when an engine already runs. With ``[engine] run_in_app`` (the default)
    only ``stonks serve`` runs it, on a thread of its own
    (REQ-ADV-STREAM-13), and a scheduler outside the app fails the start
    plainly rather than open the lake a second time. Off, every backend
    starts a detached ``python -m stonks.engine run``."""
    from stonks.engine.control import hosted_launcher
    from stonks.engine.process import session_window

    cfg = ctx.settings.engine
    session = ctx.fire.as_of
    if not cfg.enabled:
        return JobOutcome("skipped", {"reason": "engine_off"})
    if not cfg.books:
        return JobOutcome("skipped", {"reason": "no_books"})
    if not ctx.settings.streaming.enabled:
        return JobOutcome("skipped", {"reason": "live_prices_off"})
    if session_window(cfg.calendar, session) is None:
        return JobOutcome("skipped", {"reason": "market_closed", "as_of": session.isoformat()})
    control = _engine_control(ctx)
    if control.running():
        return JobOutcome("skipped", {"reason": "already_running"})
    if cfg.run_in_app and hosted_launcher() is None:
        return JobOutcome(
            "failed",
            {
                "reason": "not_in_app",
                "problem": "[engine] run_in_app is on, so only stonks serve starts the engine."
                " Run the scheduler inside the app, or turn run_in_app off",
            },
        )
    crashes = _recent_engine_crashes(ctx)
    if crashes >= cfg.crash_limit:
        # REQ-ADV-PROC-9: no automatic start after the crash limit
        return JobOutcome("skipped", {"reason": "crash_limit", "crashes": crashes})
    if problem := _engine_config_problem(ctx):
        return JobOutcome("failed", {"reason": "books_refused", "problem": problem})
    reason = f"scheduler job {ctx.spec.name} before the open of {session.isoformat()}"
    _engine_history(ctx, "start_request", reason)
    control.request_start(reason, actor=SCHEDULER_ACTOR)
    result = engine_launcher().launch(control, session)
    return JobOutcome("succeeded", {"pid": result.pid, "session": session.isoformat()})


def engine_stop_job(ctx: RunContext) -> JobOutcome:
    """Ask the running engine to stop after the close and wait for it
    (``[engine] stop_timeout_seconds``). The engine stops itself at the same
    time, so this is the backstop. It runs even with ``[engine]`` off, so an
    engine left running is still stopped."""
    control = _engine_control(ctx)
    if not control.running():
        reason = "not_running" if ctx.settings.engine.enabled else "engine_off"
        return JobOutcome("skipped", {"reason": reason})
    reason = f"scheduler job {ctx.spec.name} after the close"
    _engine_history(ctx, "stop_request", reason)
    control.request_stop(reason, actor=SCHEDULER_ACTOR)
    timeout = ctx.settings.engine.stop_timeout_seconds
    if control.wait_stopped(timeout):
        return JobOutcome("succeeded", {"stopped": True})
    return JobOutcome("failed", {"stopped": False, "waited_seconds": timeout})


# ---- building specs from config ----------------------------------------------------


def build_trigger(
    cfg: SessionTriggerConfig | DailyTriggerConfig | IntervalTriggerConfig,
) -> Trigger:
    if isinstance(cfg, SessionTriggerConfig):
        return SessionTrigger(
            cfg.calendar, anchor=cfg.anchor, offset=timedelta(minutes=cfg.offset_minutes)
        )
    if isinstance(cfg, DailyTriggerConfig):
        return DailyTrigger(
            cfg.at,
            tz=cfg.timezone,
            weekdays=frozenset(cfg.weekdays) if cfg.weekdays is not None else None,
            calendar=cfg.calendar,
        )
    return IntervalTrigger(timedelta(minutes=cfg.every_minutes))


def build_job_specs(
    config: SchedulerConfig,
    env: Mapping[str, str] | None = None,
    *,
    actions: Iterable[str] | None = None,
) -> list[JobSpec]:
    """Enabled jobs as specs. Fails fast on an unknown calendar, or on an
    action outside ``actions`` (the executor's, when given)."""
    env = os.environ if env is None else env
    known = set(actions) if actions is not None else None
    specs = []
    for job in config.jobs:
        if not job.enabled:
            continue
        if known is not None and job.action not in known:
            raise UnknownActionError(
                f"job {job.name!r}: unknown action {job.action!r}; available: {sorted(known)}"
            )
        trigger = build_trigger(job.trigger)
        _validate_calendar(trigger)
        ping = job.ping_url.get_secret_value() if job.ping_url else None
        if ping is None and job.ping_url_env:
            ping = env.get(job.ping_url_env) or None
        specs.append(
            JobSpec(
                name=job.name,
                action=job.action,
                trigger=trigger,
                params=dict(job.params),
                deadline=timedelta(minutes=job.deadline_minutes) if job.deadline_minutes else None,
                catch_up=job.catch_up or config.catch_up,
                ping_url=ping,
                retries=job.retries,
                retry_outages=job.retry_outages,
                timeout=timedelta(minutes=job.timeout_minutes) if job.timeout_minutes else None,
                lane=job.lane or job_lane(config, job.action),
                late_grace=(
                    timedelta(minutes=job.late_grace_minutes) if job.late_grace_minutes else None
                ),
                repeat_interrupted=(
                    job.repeat_interrupted
                    if job.repeat_interrupted is not None
                    else job.retries > 0 or job.action in REPEATABLE_ACTIONS
                ),
            )
        )
    return specs


def job_lane(config: SchedulerConfig, action: str) -> str:
    """The lane of a job that names none: ``trading`` for the actions in
    ``[scheduler].trading_actions``, else ``general``."""
    return TRADING_LANE if action in config.trading_actions else GENERAL_LANE


def _validate_calendar(trigger: Trigger) -> None:
    from stonks.scheduling.calendar import get_calendar

    name = getattr(trigger, "calendar", None)
    if name:
        get_calendar(name)


def cancel_after(ctx: RunContext) -> float:
    """Seconds an ingest the trading lane waits for may take before the
    scheduler asks it to stop: the job's own limit. Without one the
    executor's limit counts."""
    limit = ctx.spec.timeout
    return limit.total_seconds() if limit is not None else math.inf


def price_source(ctx: RunContext) -> str:
    """The data source of a scheduled price update: the job's ``source``
    param, else the configured default, or Yahoo while the default has no
    key (:func:`stonks.ingest.sources.registry.scheduled_source_id`)."""
    from stonks.ingest.sources.registry import scheduled_source_id

    return str(ctx.params.get("source") or scheduled_source_id(ctx.settings.sources))


def metadata_request(ctx: RunContext, tickers: Sequence[str]) -> dict[str, Any]:
    """The ``ingest_metadata`` job's ingest request: the splits and dividends
    the tick needs. The source is the job's ``source`` param, else EODHD on a
    paid plan with its key set (the free plan serves neither), else Yahoo.

    Yahoo refreshes the company's details too. EODHD charges ten calls a
    ticker for those and two for the events, and the price ingest right after
    needs what a running backfill left of the day's calls. So there the
    pipeline asks for the details of new tickers only.

    A retry asks only for what the try before could not read."""
    from stonks.ingest.sources.registry import KEYLESS_SOURCE_ID

    source = price_source(ctx)
    if not ctx.params.get("source") and ctx.settings.ensure.plans.get(source, "free") == "free":
        source = KEYLESS_SOURCE_ID
    parts = ["dividends", "splits"]
    if source == KEYLESS_SOURCE_ID:
        parts.insert(0, "profile")
    again = set(ctx.retry_tickers)
    wanted = [t for t in tickers if t in again] or list(tickers)
    return {"kind": "metadata", "source": source, "tickers": wanted, "parts": parts}


def metadata_outcome(ctx: RunContext, outcome: JobOutcome, unread: Sequence[str]) -> JobOutcome:
    """``outcome`` of an ``ingest_metadata`` run that could not read the
    splits and dividends of ``unread``. It failed when one of them is held
    or on order, even when every other ticker worked: the daily run would
    count the old shares at the new price. So the job tries those tickers
    again, and alerts when the last try still misses one. The alert and the
    stored run count them and never name them: holdings are private."""
    from stonks.scheduling.followed import tickers_at_stake

    if not unread:
        return outcome
    detail = {**outcome.detail, "events_unread": len(unread)}
    at_stake = tickers_at_stake(ctx.settings.state.path)
    held = sum(at_stake is None or t in at_stake for t in unread)
    if not held:
        return replace(outcome, detail=detail)
    error = (
        f"The splits and dividends of {held} held ticker{'' if held == 1 else 's'} could not be"
        " read. The next daily run may count the wrong number of shares."
    )
    return JobOutcome(
        "failed",
        {**detail, "held_events_unread": held, "error": error},
        retry_tickers=tuple(unread),
    )


def briefing_outcome(view: dict[str, Any]) -> JobOutcome:
    """A briefings run as a job outcome: skipped while briefings are off."""
    keys = ("kind", "as_of", "skipped", "people", "sent", "failed")
    detail = {k: view.get(k) for k in keys}
    if view.get("skipped"):
        return JobOutcome("skipped", {"reason": view["skipped"], **detail})
    return JobOutcome("succeeded", detail)


# ---- backfill top-up (docs/runbooks/switch-lake.md) -------------------------------

#: Phases the ``backfill_topup`` job runs when its params name none.
TOPUP_PHASES = ("daily_topup",)


def backfill_topup_body(ctx: RunContext) -> dict[str, Any]:
    """The ``backfill_topup`` job's request: ``params.phases`` (default
    ``daily_topup``), and ``exchanges`` and ``max_calls`` when set."""
    body: dict[str, Any] = {"phases": [str(p) for p in ctx.params.get("phases") or TOPUP_PHASES]}
    if ctx.params.get("exchanges"):
        body["exchanges"] = [str(e) for e in ctx.params["exchanges"]]
    if ctx.params.get("max_calls"):
        body["max_calls"] = int(ctx.params["max_calls"])
    return body


def backfill_topup_outcome(
    status: str, error: str | None, result: Mapping[str, Any] | None, job_id: str | None = None
) -> JobOutcome:
    """A top-up run as a job outcome. Stopping at the budget or the call
    cap is fine (the next run resumes); a unit that gave up fails the run,
    so the scheduler alerts."""
    detail: dict[str, Any] = {"job_id": job_id, "job_status": status}
    if error:
        detail["error"] = error
    if status != "succeeded" or result is None:
        return JobOutcome("failed", detail)
    keys = ("stopped", "detail", "phases", "units_done", "units_failed", "units_retry", "calls")
    detail |= {k: result.get(k) for k in keys if k in result}
    return JobOutcome("failed" if result.get("units_failed") else "succeeded", detail)


def backfill_refresh_wait(state: str) -> str | None:
    """Why ``backfill_refresh`` leaves the backfill inside the app alone
    (``None``: start it). One that runs refreshes by itself, a pause is a
    person's choice, and the first full fill is started by a person."""
    return {
        "off": "backfill_not_in_app",
        "idle": "backfill_never_started",
        "running": "backfill_running",
        "pausing": "backfill_paused",
        "paused": "backfill_paused",
    }.get(state)


def cleanup_outcome(result: Mapping[str, Any]) -> JobOutcome:
    """An account cleanup as a job outcome: ``failed`` when a step failed or
    left a record behind (the scheduler then alerts)."""
    detail = dict(result)
    if not detail.get("failed"):
        detail.pop("failed", None)
        return JobOutcome("succeeded", detail)
    return JobOutcome("failed", detail)


def retention_outcome(view: Mapping[str, Any]) -> JobOutcome:
    """A retention run as a job outcome: ``failed`` when a rule failed
    (the scheduler then alerts), the per-rule counts as the detail."""
    rules = list(view.get("rules") or [])
    failed = [r["rule"] for r in rules if r.get("status") == "failed"]
    detail: dict[str, Any] = {
        r["rule"]: r.get("counts") or {} for r in rules if r.get("status") == "done"
    }
    if failed:
        detail["failed"] = failed
    return JobOutcome("failed" if failed else "succeeded", detail)
