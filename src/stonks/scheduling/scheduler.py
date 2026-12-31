"""The built-in scheduler (roadmap 12.2).

One process runs every enabled :class:`JobSpec` on its trigger:

- **Single instance.** :class:`InstanceLock` (an OS file lock via
  ``filelock``, released by the OS if the process dies) keeps a second
  scheduler from starting. Independently, every fire is *claimed* by an
  ``INSERT OR IGNORE`` on ``scheduled_runs (job_name, run_key)``, so a fire
  can run at most once even if two schedulers did run, or a manual
  catch-up raced the loop.
- **Catch-up on start.** Fires missed while the scheduler was down (after
  the job's last recorded run, within ``catch_up_window_hours``; a job
  that never ran has nothing to catch up) are
  handled per the job's policy: ``none`` drops them, ``latest`` runs only
  the most recent, ``all`` runs up to ``max_catch_up_runs`` of the most
  recent, oldest first. Fires that already have a run row are never rerun,
  but one whose run ended with its process: a job that may run twice for a
  day (``repeat_interrupted``) starts it again under the same row, and any
  other is reported.
- **Coalescing.** While running, a job with several fires due at one
  wake-up (the machine slept, a long job held the loop) runs once, for the
  latest fire. Missed-run storms can't happen.
- **Lanes.** Jobs run one at a time in fire order on their lane (the lake
  has a single writer; the tick must follow the ingest). Trading jobs
  (``[scheduler].trading_actions``: splits and prices in, the checks on
  them, ``tick``, ``live_submit``) run on the ``trading`` lane, its own thread, so a long
  backup, backfill top-up or lab job on the ``general`` lane never delays
  them (REQ-OPS-SCHED-20). The ``local`` backend writes the lake from this
  process with nothing else to serialize the writes, so there the lanes
  take turns on one thread (``JobExecutor.concurrent_lanes``). Shutdown
  waits for the running jobs, then stops before starting the next ones.
- **Time limits.** Every run has one: the job's ``timeout`` or
  ``[scheduler].job_timeout_minutes``, the shorter. The action runs on a
  helper thread; past the limit the run is recorded failed with
  ``timed_out``, alerts, and the lane moves on (REQ-OPS-SCHED-19). Python
  cannot kill a thread, so the action keeps going in the background, and
  the job's next fire is skipped while it still runs.
- **Retries.** A job with ``retries`` (the idempotent data jobs) runs again
  after a failure, waiting ``retry_backoff_seconds`` between tries, while
  another try can still finish before its deadline. One run row, one
  alert after the last try (REQ-OPS-SCHED-18). An action that alerted
  itself is not retried. A run that passed on a retry is a log line and a
  metric, never an alert (REQ-OPS-HLT-13).
- **Restarts.** While the app drains for a restart (:meth:`Scheduler.hold`)
  no run starts. A run that only waits, for a job the drain holds or for its
  next retry, gives way: its row says so and it starts again under the same
  row once the drain is lifted or the app started again (REQ-OPS-CD-68). A
  run at work is waited for.
- **Injected time.** ``clock``, ``wait`` and ``sleep`` are parameters, so
  tests drive the loop without sleeping.

Every run records ``actor = service:scheduler``; the watchdog thread
(:class:`~stonks.scheduling.deadman.DeadlineWatchdog`) and the heartbeat
share the loop's store.
"""

from __future__ import annotations

import contextvars
import os
import socket
import sqlite3
import threading
import time
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, Protocol

from stonks.logging import get_logger
from stonks.notify import Notification, Notifier
from stonks.scheduling.config import GENERAL_LANE, SchedulerConfig
from stonks.scheduling.deadman import DeadlineWatchdog, NullPinger, Pinger
from stonks.scheduling.jobs import (
    JobExecutor,
    JobLeftRunning,
    JobOutcome,
    JobParkedForRestart,
    JobSpec,
    RunContext,
    RunPausedForRestart,
)
from stonks.scheduling.runs import (
    INTERRUPTIONS_KEY,
    MANUAL_PREFIX,
    RERUN_KEY,
    RunRecord,
    RunStore,
)
from stonks.scheduling.triggers import Fire

_log = get_logger("stonks.scheduling.scheduler")

#: How often a run's last write is tried again while the state DB cannot be
#: written (a full disk, a long lock).
FINISH_RETRY_SECONDS = 30.0


#: A job that fires again this soon makes up for a run that was cut off.
COMES_ROUND_SOON = timedelta(hours=1)


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


class SchedulerAlreadyRunningError(RuntimeError):
    """Another scheduler holds the single-instance lock."""


class InstanceLock:
    """An exclusive, non-blocking OS file lock around ``filelock``."""

    def __init__(self, path: str | Path) -> None:
        from filelock import FileLock

        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = FileLock(str(self.path))

    def acquire(self, timeout: float = 0.0) -> None:
        """Take the lock, waiting up to ``timeout`` seconds for it."""
        from filelock import Timeout

        try:
            # Poll often: serve probes the lock briefly on every pass, and a
            # slow poll could keep landing inside those probes.
            self._lock.acquire(timeout=timeout, poll_interval=0.005)
        except Timeout:
            raise SchedulerAlreadyRunningError(
                f"another scheduler holds {self.path}; refusing to start a second one"
            ) from None

    def release(self) -> None:
        if self._lock.is_locked:
            self._lock.release()

    def __enter__(self) -> InstanceLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


#: How long a starting scheduler waits for the lock. ``stonks serve``
#: takes it for an instant on each delivery pass to see whether a scheduler
#: runs (``scheduling.delivery``), so a scheduler must not give up at once.
LOCK_GRACE_SECONDS = 2.0


def _keep_asking(spec: JobSpec, outcome: JobOutcome) -> bool:
    """A provider that does not answer is asked again until the deadline."""
    return spec.retry_outages and spec.deadline is not None and bool(outcome.detail.get("outage"))


def acquire_scheduler_lock(config: SchedulerConfig, state_path: Any) -> InstanceLock:
    """Take the scheduler's instance lock with :data:`LOCK_GRACE_SECONDS`.
    Raises :class:`SchedulerAlreadyRunningError` when another scheduler
    holds it."""
    lock = InstanceLock(default_lock_path(config, state_path))
    lock.acquire(timeout=LOCK_GRACE_SECONDS)
    return lock


@dataclass(frozen=True)
class PausedRun:
    """A run that gave way to a restart or was cut off by one, as its row
    keeps it."""

    run_id: str
    at: datetime
    #: Tries that ended before it paused.
    tries: int = 0
    resume: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def of(cls, run_id: str, at: datetime, detail: Mapping[str, Any]) -> PausedRun:
        return cls(run_id, at, int(detail.get("tries") or 0), detail.get("resume") or {})


@dataclass(frozen=True)
class DueRun:
    spec: JobSpec
    fire: Fire
    catch_up: bool
    #: Set when this starts a paused run again.
    paused: PausedRun | None = None


@dataclass(frozen=True)
class RunResult:
    job_name: str
    run_id: str | None  # None when the fire was already claimed
    fire: Fire
    status: str  # succeeded | skipped | failed | already_claimed
    catch_up: bool
    detail: dict[str, Any]


@dataclass(frozen=True)
class NextRun:
    job_name: str
    action: str
    trigger: str
    next_fire: Fire | None


class Scheduler:
    def __init__(
        self,
        specs: Sequence[JobSpec],
        store: RunStore,
        *,
        settings: Any,
        notifier: Notifier,
        config: SchedulerConfig | None = None,
        pinger: Pinger | None = None,
        clock: Clock | None = None,
        instance_id: str | None = None,
        executor: JobExecutor | None = None,
        settings_provider: Callable[[], Any] | None = None,
        sleep: Callable[[float], bool] | None = None,
    ) -> None:
        """``settings_provider`` returns the settings each run gets (the
        base with the console overrides as they are now), so ``next_run``
        overrides apply without a restart; ``settings`` is the fallback.
        ``sleep(seconds)`` waits between retries and returns True when the
        scheduler is stopping (default: the stop event's wait)."""
        self.specs = list(specs)
        self.store = store
        self.settings = settings
        self._settings_provider = settings_provider
        self.notifier = notifier
        self.config = config or SchedulerConfig()
        self.pinger = pinger or NullPinger()
        self.clock = clock or SystemClock()
        self.instance_id = instance_id or f"sched_{uuid.uuid4().hex[:12]}"
        self._cursors: dict[str, datetime] = {}
        self._startup: list[DueRun] = []
        self._started = False
        self._stop = threading.Event()
        #: Set while the app drains for a restart: no new run starts, and
        #: the fires stay due so the next start catches them up (CD-44).
        self._held = threading.Event()
        #: Set by a stop and by a hold: ends the wait before a retry.
        self._disturbed = threading.Event()
        #: The job each lane is executing now (the drain waits for them).
        self._running: dict[str, str] = {}
        self._sleep = sleep
        #: Due runs not yet started, per lane (queue depth).
        self._pending: dict[str, int] = {}
        #: Actions that ran past their limit and still run, by job name.
        self._overrun: dict[str, threading.Thread] = {}
        #: Guards the catch-up list and the cursors the lanes share.
        self._plan_lock = threading.Lock()
        self.finish_retry_seconds = FINISH_RETRY_SECONDS
        if executor is None:
            from stonks.scheduling.local import LocalExecutor

            executor = LocalExecutor()
        self.executor = executor
        executor.bind_stop(self._stop)

    # ---- lifecycle ---------------------------------------------------------

    def start(self) -> None:
        """Recover interrupted rows, register this instance and plan the
        startup catch-up. Call while holding the :class:`InstanceLock`."""
        now = self.clock.now()
        recovered = self.store.recover_interrupted(now=now)
        if recovered:
            _log.warning("scheduler.recovered_interrupted", runs=len(recovered))
        self.executor.recover(self.settings)
        self.store.register_instance(
            self.instance_id, host=socket.gethostname(), pid=os.getpid(), now=now
        )
        repeats = self._plan_repeats(now)
        self._startup = self._plan_paused(now) + repeats + self._plan_catch_up(now)
        self._cursors = {spec.name: now for spec in self.specs}
        self._started = True
        _log.info(
            "scheduler.started",
            instance_id=self.instance_id,
            jobs=[s.name for s in self.specs],
            catch_up=[f"{d.spec.name}:{d.fire.key}" for d in self._startup],
        )
        again = {d.paused.run_id for d in repeats if d.paused is not None}
        self._report_cut_off([r for r in recovered if r.id not in again], now)

    def request_stop(self) -> None:
        self._stop.set()
        self._disturbed.set()

    @property
    def running_jobs(self) -> list[str]:
        """The job each busy lane runs now, sorted by name."""
        return sorted(n for n in list(self._running.values()) if n)

    @property
    def running(self) -> str | None:
        """The jobs running now, comma separated, or None."""
        names = self.running_jobs
        return ", ".join(names) if names else None

    @property
    def pending(self) -> int:
        """Due runs not yet started, over every lane."""
        return sum(self._pending.values())

    @property
    def lanes(self) -> list[str]:
        """The lanes the jobs use, ``general`` first."""
        names = {spec.lane for spec in self.specs} | {GENERAL_LANE}
        return sorted(names, key=lambda n: (n != GENERAL_LANE, n))

    @property
    def stopping(self) -> bool:
        return self._stop.is_set()

    def hold(self) -> None:
        """Start no run until :meth:`release`; due fires stay due and a run
        waiting for its next retry gives way."""
        self._held.set()
        self._disturbed.set()

    def release(self) -> None:
        self._held.clear()
        if not self.stopping:
            self._disturbed.clear()
            if self.stopping:  # it came in between
                self._disturbed.set()

    @property
    def paused(self) -> list[DueRun]:
        """The runs that gave way to a restart and wait to start again."""
        with self._plan_lock:
            return [d for d in self._startup if d.paused is not None]

    def adopt(self, paused: DueRun) -> None:
        """Start ``paused`` again once nothing is held: one of this
        scheduler's own runs, or a Run now's."""
        with self._plan_lock:
            self._startup.append(paused)

    @property
    def held(self) -> bool:
        return self._held.is_set()

    def stop(self) -> None:
        self.store.mark_stopped(self.instance_id, now=self.clock.now())
        self.executor.close()
        _log.info("scheduler.stopped", instance_id=self.instance_id)

    # ---- planning ----------------------------------------------------------

    def _plan_paused(self, now: datetime) -> list[DueRun]:
        """The runs the last restart paused. Whatever a job's catch-up policy:
        these had started."""
        specs = {s.name: s for s in self.specs}
        since = now - timedelta(hours=self.config.catch_up_window_hours)
        return [
            DueRun(
                specs[r.job_name],
                _fire_of(r),
                r.catch_up,
                PausedRun.of(r.id, r.finished_at or now, r.detail or {}),
            )
            for r in self.store.paused_runs(since=since)
            if r.job_name in specs
        ]

    def _plan_repeats(self, now: datetime) -> list[DueRun]:
        """The runs that ended with their process and may run twice
        (``repeat_interrupted``). Each interruption counts as a try, so a run
        that takes the process down with it does not do so for ever. One
        whose next fire came meanwhile is left to that fire, as in the
        catch-up."""
        specs = {s.name: s for s in self.specs if s.repeat_interrupted and s.catch_up != "none"}
        since = now - timedelta(hours=self.config.catch_up_window_hours)
        out = []
        for r in self.store.interrupted_runs(since=since):
            spec = specs.get(r.job_name)
            if spec is None or r.run_key.startswith(MANUAL_PREFIX):
                continue
            detail = r.detail or {}
            tries = int(detail.get(INTERRUPTIONS_KEY) or 1)
            if tries > max(1, spec.retries):
                continue
            if spec.catch_up != "all" and spec.trigger.fires_between(r.scheduled_for, now):
                continue
            paused = PausedRun(r.id, r.finished_at or now, tries, detail.get("resume") or {})
            out.append(DueRun(spec, _fire_of(r), True, paused))
        return out

    def _report_cut_off(self, runs: Sequence[RunRecord], now: datetime) -> None:
        """Tell the admins of the runs that ended with their process and are
        not started again. A job that comes round within the hour makes up
        for it by itself, so it is only logged."""
        specs = {s.name: s for s in self.specs}
        for r in runs:
            spec = specs.get(r.job_name)
            coming = spec.trigger.next_fire(now) if spec is not None else None
            if coming is not None and coming.scheduled_for - now <= COMES_ROUND_SOON:
                continue
            try:
                self._notify_failed(
                    r.job_name,
                    r.id,
                    _fire_of(r),
                    "The scheduler stopped while this job ran, so it did not finish."
                    " It does not start again by itself. Run it from Schedule if you"
                    " still need it.",
                )
            except Exception as exc:  # an alert never stops the start
                _log.error("scheduler.cut_off_not_reported", job=r.job_name, error=str(exc))

    def _plan_catch_up(self, now: datetime) -> list[DueRun]:
        window_start = now - timedelta(hours=self.config.catch_up_window_hours)
        out: list[DueRun] = []
        for spec in self.specs:
            if spec.catch_up == "none":
                continue
            last = self.store.last_scheduled_for(spec.name)
            if last is None:
                # Never ran: nothing was missed, so a fresh install or a
                # newly added job doesn't replay yesterday on first start.
                continue
            start = max(window_start, last)
            fires = spec.trigger.fires_between(start, now)
            if not fires:
                continue
            done = self.store.keys_with_runs(spec.name, [f.key for f in fires])
            if spec.catch_up == "latest":
                chosen = [fires[-1]] if fires[-1].key not in done else []
            else:
                todo = [f for f in fires if f.key not in done]
                chosen = todo[-self.config.max_catch_up_runs :]
            out.extend(DueRun(spec, f, catch_up=True) for f in chosen)
        return sorted(out, key=lambda d: (d.fire.scheduled_for, d.spec.name))

    def due(self, now: datetime) -> list[DueRun]:
        """What should run at ``now``: pending startup catch-ups plus, per
        job, the latest fire since the previous wake-up. Doesn't advance."""
        if not self._started:
            raise RuntimeError("call start() first")
        out = list(self._startup)
        planned = {(d.spec.name, d.fire.key) for d in out}
        for spec in self.specs:
            fires = spec.trigger.fires_between(self._cursors[spec.name], now)
            if fires and (spec.name, fires[-1].key) not in planned:
                if len(fires) > 1:
                    _log.warning("scheduler.coalesced", job=spec.name, skipped=len(fires) - 1)
                out.append(DueRun(spec, fires[-1], catch_up=False))
        return sorted(out, key=lambda d: (d.fire.scheduled_for, d.spec.name))

    def next_runs(self, now: datetime | None = None) -> list[NextRun]:
        now = now or self.clock.now()
        return [
            NextRun(s.name, s.action, s.trigger.describe(), s.trigger.next_fire(now))
            for s in self.specs
        ]

    def seconds_until_next_wake(self, now: datetime, lane: str | None = None) -> float:
        wake = self.config.poll_seconds
        for spec in self.specs:
            if lane is not None and spec.lane != lane:
                continue
            nxt = spec.trigger.next_fire(now)
            if nxt is not None:
                wake = min(wake, (nxt.scheduled_for - now).total_seconds())
        return max(wake, 0.0)

    # ---- running -----------------------------------------------------------

    def run_pending(self, lane: str | None = None) -> list[RunResult]:
        """Run everything due now on ``lane`` (every lane when None), in
        fire order; stops early on shutdown.

        A job's cursor only moves past ``now`` once its due run has been
        attempted, so a store error part-way through a batch leaves the
        remaining fires due for the next wake-up instead of dropping them
        (the claim keeps the ones that did run from running twice).
        """
        if self._held.is_set():
            # Draining for a restart: the cursors do not move, so what falls
            # due now runs after the drain is lifted or after the start.
            return []
        now = self.clock.now()
        with self._plan_lock:
            batch = [d for d in self.due(now) if lane is None or d.spec.lane == lane]
        mine = {s.name for s in self.specs if lane is None or s.lane == lane}
        waiting = {d.spec.name for d in batch}
        results = []
        key = lane or "*"
        self._pending[key] = len(batch)
        try:
            for due in batch:
                if self._held.is_set():
                    _log.info("scheduler.held_before_run", job=due.spec.name, run_key=due.fire.key)
                    break
                if self.stopping:
                    _log.info("scheduler.stop_before_run", job=due.spec.name, run_key=due.fire.key)
                    break
                results.append(
                    self._skip_late(due)
                    or self.run_one(due.spec, due.fire, catch_up=due.catch_up, paused=due.paused)
                )
                self._pending[key] -= 1
                with self._plan_lock:
                    if due in self._startup:
                        self._startup.remove(due)
                if not any(d.spec.name == due.spec.name for d in batch[batch.index(due) + 1 :]):
                    waiting.discard(due.spec.name)
        finally:
            self._pending.pop(key, None)
            with self._plan_lock:
                for name in self._cursors:
                    if name in mine and name not in waiting:
                        self._cursors[name] = now
        return results

    def _skip_late(self, due: DueRun) -> RunResult | None:
        """Record a run that comes too late to be of use (``late_grace``) as
        skipped, or None when it should run. The health check
        ``missed_fires`` tells the admins of it, as of every late run."""
        spec, fire, now = due.spec, due.fire, self.clock.now()
        late = now - fire.scheduled_for
        if spec.late_grace is None or due.paused is not None or late <= spec.late_grace:
            return None
        run_id = self.store.claim(
            spec, fire, instance_id=self.instance_id, now=now, catch_up=due.catch_up
        )
        if run_id is None:
            return RunResult(spec.name, None, fire, "already_claimed", due.catch_up, {})
        detail = {"reason": "missed_window", "late_minutes": int(late.total_seconds() // 60)}
        self._finish(run_id, JobOutcome("skipped", detail), None)
        _log.warning("scheduler.missed_window", job=spec.name, run_key=fire.key, **detail)
        return RunResult(spec.name, run_id, fire, "skipped", due.catch_up, detail)

    def run_one(
        self,
        spec: JobSpec,
        fire: Fire,
        *,
        catch_up: bool = False,
        paused: PausedRun | None = None,
    ) -> RunResult:
        started = self.clock.now()
        run_id: str | None
        if paused is None:
            run_id = self.store.claim(
                spec, fire, instance_id=self.instance_id, now=started, catch_up=catch_up
            )
        else:
            again = self.store.reopen(paused.run_id, instance_id=self.instance_id, now=started)
            run_id = paused.run_id if again else None
        if run_id is None:
            _log.info("scheduler.already_claimed", job=spec.name, run_key=fire.key)
            return RunResult(spec.name, None, fire, "already_claimed", catch_up, {})
        log = _log.bind(run_id=run_id, job=spec.name, run_key=fire.key, catch_up=catch_up)
        log.info("scheduler.run_started", scheduled_for=fire.scheduled_for.isoformat())
        if spec.ping_url:
            self.pinger.ping(spec.ping_url, "start", run_id=run_id)
        self._running[spec.lane] = spec.name
        try:
            outcome, attempts, gave_up = self._execute_with_retries(
                spec, fire, run_id, started, log, paused
            )
            if outcome.detail.get(RERUN_KEY):
                # Stored while it still counts as running, so the app never
                # exits before the row says it starts again.
                self._finish(run_id, outcome, None)
                at = self.clock.now()
                self.adopt(DueRun(spec, fire, catch_up, PausedRun.of(run_id, at, outcome.detail)))
                log.info("scheduler.run_paused", tries=outcome.detail.get("tries"))
                return RunResult(spec.name, run_id, fire, outcome.status, catch_up, outcome.detail)
        finally:
            self._running.pop(spec.lane, None)
        error = outcome.detail.get("error") if outcome.status == "failed" else None
        self._finish(run_id, outcome, error)
        log.info("scheduler.run_finished", status=outcome.status)
        if outcome.status == "succeeded" and attempts > 1:
            # A fault that cleared on a retry: a log line and a metric
            # (``stonks_scheduled_job_recovered_runs_total``), never an alert
            # (REQ-OPS-HLT-13).
            log.info("scheduler.run_recovered", attempts=attempts)
        if spec.ping_url:
            event = "fail" if outcome.status == "failed" else "success"
            self.pinger.ping(spec.ping_url, event, run_id=run_id, body=str(outcome.detail))
        if outcome.status == "failed" and not outcome.alerted:
            message = str(error or outcome.detail)
            if spec.retries:
                message += f" Failed after {attempts} {'try' if attempts == 1 else 'tries'}."
            if gave_up == "deadline":
                message += " Stopped retrying: another try could not finish before the deadline."
            self._notify_failed(spec.name, run_id, fire, message, attempts=attempts)
        return RunResult(spec.name, run_id, fire, outcome.status, catch_up, outcome.detail)

    def _notify_failed(
        self, job: str, run_id: str, fire: Fire, message: str, **fields: Any
    ) -> None:
        self.notifier.notify(
            Notification(
                level="error",
                title=f"scheduled job {job} failed",
                message=message,
                fields={
                    "job": job,
                    "run_id": run_id,
                    "run_key": fire.key,
                    "scheduled_for": fire.scheduled_for.isoformat(),
                    **fields,
                },
            )
        )

    def _finish(self, run_id: str, outcome: JobOutcome, error: Any) -> None:
        """Close the run's row. A state DB that cannot be written (a full
        disk, a long lock) never loses the outcome: the write is tried again
        every :data:`FINISH_RETRY_SECONDS` until it lands, so the row does
        not stay ``running`` (REQ-OPS-XC-13). A stop before that leaves it
        to ``recover_interrupted``."""
        finished_at = self.clock.now()

        def write() -> None:
            self.store.finish(
                run_id, outcome.status, now=finished_at, detail=outcome.detail, error=error
            )

        def later() -> None:
            timer = threading.Timer(self.finish_retry_seconds, again)
            timer.daemon = True
            timer.start()

        def again() -> None:
            if self.stopping:
                return
            try:
                write()
            except sqlite3.Error as exc:
                _log.warning("scheduler.finish_still_failing", run_id=run_id, error=str(exc))
                later()
            else:
                _log.info("scheduler.finished_late", run_id=run_id)

        try:
            write()
        except sqlite3.Error as exc:
            _log.error("scheduler.finish_failed", run_id=run_id, error=str(exc))
            later()

    def _execute_with_retries(
        self,
        spec: JobSpec,
        fire: Fire,
        run_id: str,
        now: datetime,
        log: Any,
        paused: PausedRun | None = None,
    ) -> tuple[JobOutcome, int, str | None]:
        """Run the action, then retry a failure up to ``spec.retries`` times
        with backoff (REQ-OPS-SCHED-18). A job with ``retry_outages`` goes on
        until its deadline while the data provider does not answer. Returns the last outcome, the
        number of tries and why retrying stopped early (``deadline``,
        ``stopping``) or None. A run a restart ``paused`` goes on counting
        its tries. One that gives way to a restart comes back with
        ``rerun`` in its detail."""
        attempts = 1 if paused is None else paused.tries + 1
        begun = now
        outcome = self._execute(
            spec, fire, run_id, begun, log, resume=paused.resume if paused else None
        )
        gave_up: str | None = None
        while (
            outcome.status == "failed"
            and not outcome.alerted
            and not outcome.detail.get("timed_out")
            and (attempts <= spec.retries or _keep_asking(spec, outcome))
        ):
            wait = self._backoff(attempts)
            took = self.clock.now() - begun
            if spec.deadline is not None:
                finish = self.clock.now() + timedelta(seconds=wait) + took
                if finish > fire.scheduled_for + spec.deadline:
                    gave_up = "deadline"
                    log.warning("scheduler.retry_past_deadline", attempts=attempts)
                    break
            log.warning(
                "scheduler.run_retrying",
                attempt=attempts,
                wait_seconds=wait,
                error=str(outcome.detail.get("error", "")),
            )
            ended = self._rest(wait)
            if ended == "held":
                return self._paused_outcome(attempts), attempts, None
            if ended == "stopping":
                gave_up = "stopping"
                log.info("scheduler.retry_stopped", attempts=attempts)
                break
            attempts += 1
            begun = self.clock.now()
            outcome = self._execute(
                spec, fire, run_id, begun, log, outcome.retry_tickers, outcome.resume
            )
        if outcome.detail.get(RERUN_KEY):
            return self._paused_outcome(attempts - 1, outcome.detail), attempts, None
        if spec.retries:
            outcome = JobOutcome(
                outcome.status, {**outcome.detail, "attempts": attempts}, outcome.alerted
            )
        return outcome, attempts, gave_up

    @staticmethod
    def _paused_outcome(tries: int, detail: Mapping[str, Any] | None = None) -> JobOutcome:
        return JobOutcome(
            "skipped",
            {"reason": "paused_for_restart", RERUN_KEY: True, "tries": tries, **(detail or {})},
        )

    def _rest(self, seconds: float) -> Literal["rested", "held", "stopping"]:
        """Wait before a retry. A hold ends the wait: nothing runs in it, so
        a restart never has to sit it out."""
        end = time.monotonic() + seconds
        while True:
            if self._held.is_set():
                return "held"
            if self.stopping:
                return "stopping"
            if self._sleep is not None:
                stopped = self._sleep(seconds)
                if self._held.is_set():
                    return "held"
                return "stopping" if stopped else "rested"
            left = end - time.monotonic()
            if left <= 0:
                return "rested"
            self._disturbed.wait(left)

    def _backoff(self, retry: int) -> float:
        """The wait before retry number ``retry`` (1-based); the last step repeats."""
        steps = self.config.retry_backoff_seconds
        return float(steps[min(retry, len(steps)) - 1])

    def _execute(
        self,
        spec: JobSpec,
        fire: Fire,
        run_id: str,
        now: datetime,
        log: Any,
        retry_tickers: tuple[str, ...] = (),
        resume: Mapping[str, Any] | None = None,
    ) -> JobOutcome:
        ctx = RunContext(
            spec=spec,
            fire=fire,
            run_id=run_id,
            now=now,
            settings=self._current_settings(log),
            notifier=self.notifier,
            executor=self.executor,
            retry_tickers=retry_tickers,
            resume=resume or {},
            keep=lambda resume: self.store.keep(run_id, resume),
        )
        previous = self._overrun.get(spec.name)
        if previous is not None and previous.is_alive():
            log.warning("scheduler.previous_run_still_running")
            return JobOutcome("skipped", {"reason": "previous_run_still_running"})
        self._overrun.pop(spec.name, None)
        limit = self.timeout_seconds(spec)
        outcomes: list[JobOutcome] = []
        stops: list[BaseException] = []

        def target() -> None:
            try:
                outcomes.append(self._call(ctx, log))
            except BaseException as exc:  # a stop signal: raised again below
                stops.append(exc)

        thread = threading.Thread(
            target=contextvars.copy_context().run,
            args=(target,),
            name=f"stonks-scheduled-{spec.name}",
            daemon=True,
        )
        thread.start()
        thread.join(limit)
        if thread.is_alive():
            self._overrun[spec.name] = thread
            minutes = limit / 60.0
            log.error("scheduler.run_timed_out", timeout_minutes=round(minutes, 3))
            return JobOutcome(
                "failed",
                {
                    "error": (
                        f"The job timed out after {minutes:g} minutes. Its work may still "
                        "finish in the background, and it starts again only after that."
                    ),
                    "timed_out": True,
                    "timeout_minutes": round(minutes, 3),
                },
            )
        if stops:
            raise stops[0]
        return outcomes[0]

    def timeout_seconds(self, spec: JobSpec) -> float:
        """The run's time limit: the job's own, capped by the global one."""
        limit = self.config.job_timeout_minutes * 60.0
        if spec.timeout is not None:
            limit = min(limit, spec.timeout.total_seconds())
        return limit

    def _call(self, ctx: RunContext, log: Any) -> JobOutcome:
        try:
            return self.executor.execute(ctx)
        except RunPausedForRestart as exc:
            return JobOutcome(
                "skipped",
                {"reason": "paused_for_restart", RERUN_KEY: True, "resume": exc.resume},
            )
        except JobParkedForRestart as exc:
            log.info("scheduler.run_parked", job_id=exc.job_id)
            return JobOutcome(
                "skipped",
                {"reason": "paused_for_restart", "job_id": exc.job_id, "detail": str(exc)},
            )
        except JobLeftRunning as exc:
            log.warning("scheduler.job_left_running", job_id=exc.job_id, error=str(exc))
            return JobOutcome(
                "failed", {"job_id": exc.job_id, "error": str(exc)}, resume=exc.resume
            )
        except Exception as exc:
            log.error("scheduler.run_raised", error=str(exc), error_type=type(exc).__name__)
            from stonks.store.failures import storage_failure

            # a full disk, a held lock or a lost database reads as a plain
            # sentence (REQ-OPS-XC-13); the log keeps the raw error
            error = storage_failure(exc) or f"{type(exc).__name__}: {exc}"
            return JobOutcome("failed", {"error": error})

    def _current_settings(self, log: Any) -> Any:
        if self._settings_provider is None:
            return self.settings
        try:
            return self._settings_provider()
        except Exception as exc:  # a locked state DB must not fail the job
            log.warning("scheduler.settings_unreadable", error=str(exc))
            return self.settings

    # ---- the loop ----------------------------------------------------------

    def run_forever(
        self,
        *,
        wait: Callable[[float], object] | None = None,
        watchdog: DeadlineWatchdog | None = None,
    ) -> None:
        """Loop until :meth:`request_stop`. ``wait(seconds)`` sleeps (the
        default waits on the stop event, so a stop wakes it at once)."""
        wait = wait or self._stop.wait
        if not self._started:
            self.start()
        dog_thread = self._start_background(watchdog)
        if not self.executor.concurrent_lanes:
            try:
                self._lane_loop(None, wait)
            finally:
                self.request_stop()
                dog_thread.join(timeout=5)
                self.stop()
            return
        lanes = [
            threading.Thread(
                target=self._lane_loop,
                args=(lane, self._stop.wait),
                name=f"stonks-scheduler-{lane}",
                daemon=True,
            )
            for lane in self.lanes
            if lane != GENERAL_LANE
        ]
        for thread in lanes:
            thread.start()
        try:
            self._lane_loop(GENERAL_LANE, wait)
        finally:
            self.request_stop()
            for thread in lanes:
                thread.join()
            dog_thread.join(timeout=5)
            self.stop()

    def _lane_loop(self, lane: str | None, wait: Callable[[float], object]) -> None:
        """Run ``lane``'s due jobs (every lane's when None) until the stop,
        waking at its next fire."""
        while not self.stopping:
            try:
                self.run_pending(lane)
                self.store.heartbeat(self.instance_id, now=self.clock.now())
            except Exception as exc:  # e.g. a locked DB: retry next wake-up
                _log.error(
                    "scheduler.iteration_failed",
                    lane=lane,
                    error=str(exc),
                    error_type=type(exc).__name__,
                )
            now = self.clock.now()
            if self.stopping:
                break
            wait(self.seconds_until_next_wake(now, lane))

    def _start_background(self, watchdog: DeadlineWatchdog | None) -> threading.Thread:
        """Heartbeat (so liveness holds while a long job runs) and the
        deadline watchdog, off the job thread."""

        def loop() -> None:
            while not self._stop.wait(self.config.watchdog_seconds):
                try:
                    now = self.clock.now()
                    self.store.heartbeat(self.instance_id, now=now)
                    if watchdog is not None:
                        watchdog.check(now)
                except Exception as exc:  # must outlive a bad check
                    _log.error("deadman.watchdog_failed", error=str(exc))

        thread = threading.Thread(target=loop, name="stonks-scheduler-watchdog", daemon=True)
        thread.start()
        return thread


def _fire_of(record: RunRecord) -> Fire:
    as_of = date.fromisoformat(record.as_of) if record.as_of else record.scheduled_for.date()
    return Fire(record.scheduled_for, as_of, record.run_key)


def default_lock_path(config: SchedulerConfig, state_path: str | Path) -> Path:
    return (
        Path(config.lock_path) if config.lock_path else Path(state_path).parent / "scheduler.lock"
    )
