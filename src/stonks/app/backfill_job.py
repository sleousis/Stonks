"""The full EODHD backfill as a long-running job inside the app (``stonks
serve``), so the app stays the lake's one writer while people use the
console, run lab tests and fetch data (docs/backfill.md).

It runs the same phases, budget and crash guard as ``stonks ingest backfill
run`` on a thread of its own, and shares the lake like this:

- every write batch goes through the ``lake_write`` lane, the queue every
  other lake writer of the app uses. The backfill holds the lane for one
  batch at a time and queues again for the next, so a job waiting on the
  lane runs between two batches. A long batch (a bulk day of tens of
  thousands of tickers) also lets waiting work in between its chunks, so a
  short write such as a universe create gets in within one chunk, not
  after the hours the whole day takes. Fetching never holds it. While it waits
  for the lane it beats its heartbeat, says so in ``detail``, gives way to
  a pause at once, and stops after ``lane_wait_minutes`` with the reason;
- readers (API requests, lab runs) never wait: DuckDB lets them read while
  a write is in progress.

Pause stops it after the batch in flight is stored; resume carries on from
``backfill_units``. What it was doing (running, paused, finished) is kept in
``backfill_app.json`` next to the state database, so an app restart brings
it back as it was. A run that ends by itself while its wish still says
running (a database error, a lake writer that stayed busy) starts again
after a pause that grows from one minute to thirty. ``[ingest.backfill] run_in_app`` turns it on, and
``auto_start`` starts it when the app starts.

It pauses itself when the lake's disk falls below the floor of the
``disk_space`` health check, says so in ``detail``, and stays paused, over
a restart too, until an admin resumes it (REQ-DATA-BF-15). Start, pause,
resume and retry each leave an audit row with who and why
(REQ-DATA-BF-14), and so does a pause of its own.

Progress: the backfill is not a runner job, so it keeps its own
:class:`~stonks.core.progress.ProgressTracker` (docs/design/live-progress.md,
4.2): one step per phase counted in units, the calls left today as the
running phase's detail, refreshed after each stored batch and on every
status read, and frozen when the run ends. ``BackfillStatusView.progress``
carries it (``None`` before the first run since the app started).
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal, NamedTuple

from pydantic import BaseModel, ConfigDict, Field

from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConfigurationError, ConflictError, ValidationError
from stonks.app.jobs import JobProgress, JobRunner
from stonks.app.last_known import LastKnown, Reading
from stonks.app.pagination import Page, PageWindow
from stonks.app.reasons import Reason
from stonks.app.serialize import UtcDatetime
from stonks.app.universes import LAKE_WRITE_LANE
from stonks.config import Settings
from stonks.core.progress import ProgressTracker, StepHandle
from stonks.ingest.sources.base import DataSource
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.ingest.backfill.service import BackfillStatus
    from stonks.ingest.backfill.state import BackfillState
    from stonks.store.state import SqliteState

_log = get_logger("stonks.app.backfill_job")

#: Where the job keeps what it was doing, next to the state database.
CONTROL_FILE = "backfill_app.json"
#: Longest wait for the backfill thread to store its batch when the app stops.
STOP_TIMEOUT_SECONDS = 60.0
#: The pause before a run that ended by itself starts again: the first one,
#: doubled each time it ends again, up to the longest. A run that lasted
#: longer than the longest pause starts the count over.
RESTART_FIRST_SECONDS = 60.0
RESTART_MAX_SECONDS = 1800.0
#: How long a status request waits for fresh per phase counts before it
#: answers with the last ones read (P49).
STATUS_WAIT_SECONDS = 2.0
STATUS_REFRESHING = (
    "the backfill status is being refreshed; the counts shown are the last ones read"
)
STATUS_REFRESH_FAILED = (
    "the backfill status could not be refreshed ({error}); the counts shown are the last ones read"
)
#: Sleeps up to this long are the request pace, never cut short by a stop.
_PACE_SECONDS = 5.0
#: Fewest seconds between two progress refreshes from the run's own thread.
_PROGRESS_SECONDS = 2.0
#: Longest wait for the ``lake_write`` lane between two heartbeats and
#: stop checks.
_LANE_POLL_SECONDS = 2.0

#: Who a pause of the backfill's own is audited under.
BACKFILL_ACTOR = "service:backfill"
#: Who a call from inside the app is audited under when it names nobody.
APP_ACTOR = "service:app"
_AUDIT_TARGET = "backfill"
BackfillAction = Literal["backfill.start", "backfill.pause", "backfill.resume", "backfill.retry"]

#: What starting again would not cure: a person has to change something.
_SETUP_ERRORS = (ConfigurationError, ValidationError, ConflictError)

RunState = Literal["off", "idle", "running", "pausing", "paused", "finished", "stopped", "failed"]
_Desired = Literal["running", "paused", "finished"]


class BackfillStartRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Backfill phase ids to run (default: every phase, in order, but those
    #: that run on request only).
    phases: list[str] | None = None
    #: Only units of these exchange codes, e.g. ``["US", "LSE"]``.
    exchanges: list[str] | None = None
    #: API calls a UTC day may reach (default ``[ingest.backfill] daily_budget``).
    budget: int | None = Field(default=None, ge=1)


class BackfillStartBody(BackfillStartRequest):
    """``POST /api/ingest/backfill/start``: what to run, and why."""

    reason: Reason

    def request(self) -> BackfillStartRequest:
        return BackfillStartRequest(**self.model_dump(exclude={"reason"}))


class BackfillReasonBody(BaseModel):
    """Pause or resume, and why."""

    model_config = ConfigDict(extra="forbid")

    reason: Reason


class BackfillRetryBody(BackfillReasonBody):
    #: Phases whose failed units to try again (default: every phase).
    phases: list[str] | None = None


class BackfillRetryView(BaseModel):
    #: How many failed units will be tried again.
    units: int
    #: The phases asked for (``None``: every phase).
    phases: list[str] | None


class BackfillFailedUnitView(BaseModel):
    """A part of a phase given up on after its last attempt."""

    phase: str
    title: str
    #: What failed: a ticker, an exchange, a day, a calendar.
    unit: str
    exchange: str | None
    #: The last error, without secrets (``None``: none was recorded).
    error: str | None
    attempts: int
    #: Runs that died while this part was being written.
    crashes: int
    failed_at: UtcDatetime


class BackfillPhaseView(BaseModel):
    phase: str
    title: str
    listed: bool
    done: int
    failed: int
    retry: int
    remaining: int
    calls: int
    rows: int
    #: Calls the remaining units should take (``None``: not listed yet).
    calls_left: int | None
    #: When a part of the phase was last fetched (``None``: never).
    fetched_at: UtcDatetime | None = None
    #: How many of the remaining parts are waiting to be fetched again.
    refresh_left: int = 0
    #: Days after which the phase fetches a part again (``None``: it is
    #: fetched once).
    refresh_days: float | None = None


class BackfillPreviewView(BaseModel):
    """What a phase that runs on request only would do. Nothing runs."""

    phase: str
    title: str
    #: Parts it would run (tickers).
    units: int
    #: Stored rows it would read again.
    rows: int
    #: Requests to the source, at least, and the hours they take at its pace.
    requests: int
    hours: float


class BackfillDayView(BaseModel):
    day: date
    calls: int
    vendor_used: int | None
    vendor_limit: int | None


class BackfillStatusView(BaseModel):
    """What ``stonks ingest backfill status --json`` prints, plus the job."""

    #: ``off`` (``run_in_app`` is false), ``idle``, ``running``, ``pausing``
    #: (storing its last batch), ``paused``, ``finished``, ``stopped`` (the
    #: app stopped it) or ``failed``.
    state: RunState
    running: bool
    paused: bool
    run_in_app: bool
    #: What the job runs (``None``: every phase, every exchange).
    request: BackfillStartRequest | None = None
    started_at: UtcDatetime | None = None
    stopped_at: UtcDatetime | None = None
    #: How the last run ended (the runner's reason) and why. ``disk``: it
    #: paused itself because the lake's disk is too full.
    last_stop: str | None = None
    detail: str | None = None
    error: str | None = None
    #: Units the current or last run stored, failed or left to retry.
    units_done: int = 0
    units_failed: int = 0
    calls: int = 0
    phases: list[BackfillPhaseView]
    today: BackfillDayView
    daily_budget: int
    calls_left: int
    #: Days left at the daily budget (``None``: no budget).
    eta_days: float | None
    #: Seconds since the per phase counts were read (``None``: not read
    #: yet). The counts come from the last read that finished (P49).
    summary_age_seconds: float | None = None
    #: Set when the counts could not be read fresh in time, e.g. "the
    #: backfill status is being refreshed".
    note: str | None = None
    #: The current or last run's progress: one step per phase, counted in
    #: units (``None`` before the first run since the app started).
    progress: JobProgress | None = None


def check_start(settings: Settings, request: BackfillStartRequest) -> list[str]:
    """The phase ids to run, after the checks that need no store."""
    from stonks.ingest.backfill.registry import select_phases
    from stonks.ingest.backfill.service import BackfillSetupError, check_plan

    if not settings.ingest.backfill.run_in_app:
        raise ConflictError(
            "the backfill runs inside the app only with [ingest.backfill] run_in_app = true; "
            "without it, run `stonks ingest backfill run` with the app stopped"
        )
    try:
        check_plan("eodhd", settings.ensure.plans)
    except BackfillSetupError as exc:
        raise ConfigurationError(str(exc)) from exc
    try:
        phases = select_phases(request.phases or None)
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc
    return [p.phase_id for p in phases]


class _Saved(NamedTuple):
    """What the control file remembers over a restart."""

    desired: _Desired
    request: BackfillStartRequest | None
    #: Why the backfill paused itself (``None``: a person paused it).
    paused_by_disk: str | None = None


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _close(source: Any) -> None:
    close = getattr(source, "close", None)
    if close is not None:
        close()


class BackfillJobService:
    """Starts, pauses, resumes and reports the in-app backfill."""

    def __init__(self, context: AppContext, runner: JobRunner | None = None) -> None:
        self._ctx = context
        self._jobs = runner
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._source_factory: Callable[[], DataSource] | None = None
        self._clock: Callable[[], datetime] = _utcnow
        self._sleep: Callable[[float], None] | None = None
        self._state: RunState = "idle"
        self._request: BackfillStartRequest | None = None
        self._started_at: datetime | None = None
        self._stopped_at: datetime | None = None
        self._last_stop: str | None = None
        self._detail: str | None = None
        self._error: str | None = None
        #: What the running run does now (its last heartbeat), shown as
        #: ``detail`` until the run ends.
        self._activity: str | None = None
        self._counts = (0, 0, 0)
        #: The per phase counts, read by one thread at a time and served
        #: from the last read when a fresh one is slow (P49).
        self._report: LastKnown[BackfillStatus] = LastKnown(
            "backfill-status", wait_seconds=STATUS_WAIT_SECONDS
        )
        self._progress = _PhaseProgress()
        #: Who stopped the run while its wish stays ``running``: a restart
        #: (``drain``, CD-47), a backup or a restore (REQ-OPS-XC-14). It
        #: starts again when the last one lets go.
        self._holds: set[str] = set()
        #: The restart that waits for its moment, and that moment (``None``:
        #: it follows as soon as the stopped run has ended).
        self._restart: threading.Timer | None = None
        self._restart_at: datetime | None = None
        self._restarts = 0
        #: The app is stopping: nothing starts again.
        self._closing = False

    def use_source(
        self,
        factory: Callable[[], DataSource],
        *,
        clock: Callable[[], datetime] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        """Tests: a fake vendor (and a clock and sleep)."""
        self._source_factory = factory
        if clock is not None:
            self._clock = clock
        self._sleep = sleep

    # ---- control -----------------------------------------------------------------------

    def start(
        self,
        request: BackfillStartRequest,
        *,
        actor: str = APP_ACTOR,
        reason: str | None = None,
        action: BackfillAction = "backfill.start",
    ) -> BackfillStatusView:
        """Start for a person: refused while the disk is too full, audited
        with ``actor`` and ``reason`` before anything runs."""
        check_start(self._ctx.settings, request)
        with self._lock:
            if self._alive():
                raise ConflictError("the backfill is already running")
        problem = self._low_disk()
        if problem is not None:
            raise ConflictError(f"the backfill cannot run: {problem}")
        with self._ctx.state() as state:
            self._audit(state, actor, action, reason, request.model_dump(exclude_none=True))
        with self._lock:
            self._restarts = 0
        self._start(request)
        return self.status()

    def _start(
        self, request: BackfillStartRequest, *, planned: threading.Timer | None = None
    ) -> None:
        """Launch the run thread, for the restart ``planned`` only while it
        still stands. Reads no store: crash recovery and the
        rest run on the backfill's own thread, so app startup never waits
        on them (P49)."""
        check_start(self._ctx.settings, request)
        with self._lock:
            if planned is not None and self._restart is not planned:
                return  # cancelled, held or replaced meanwhile
            if self._alive():
                raise ConflictError("the backfill is already running")
            self._cancel_restart()
            self._save("running", request)
            self._launch(request)

    # ---- starting again ----------------------------------------------------------------

    def _wanted(self) -> bool:
        saved = self._load()
        return saved is not None and saved.desired == "running"

    def _cancel_restart(self) -> bool:
        """Drop the restart that waits (the caller holds ``_lock``).
        Returns whether there was one."""
        timer, self._restart, self._restart_at = self._restart, None, None
        if timer is None:
            return False
        timer.cancel()
        return True

    def _restart_after(self, seconds: float) -> None:
        """Start again in ``seconds``, unless the app stops, someone holds
        the backfill or it is not wanted any more (the caller holds
        ``_lock``)."""
        self._cancel_restart()
        if self._closing or self._holds or not self._wanted():
            return
        timer = threading.Timer(seconds, lambda: self._start_again(timer))
        timer.name, timer.daemon = "stonks-backfill-restart", True
        self._restart = timer
        if seconds > 0:
            self._restart_at = self._clock() + timedelta(seconds=seconds)
            _log.info("backfill_job.restart_planned", seconds=seconds)
        timer.start()

    def _restart_later(self) -> None:
        """Start again after the next, longer pause (the caller holds
        ``_lock``)."""
        pause = min(RESTART_FIRST_SECONDS * 2**self._restarts, RESTART_MAX_SECONDS)
        self._restarts = min(self._restarts + 1, 16)
        self._restart_after(pause)

    def _start_again(self, timer: threading.Timer) -> None:
        """The timer's end: wait for the old run to be really over, then
        start from the saved wish. Never raises."""
        self.wait()
        with self._lock:
            saved = self._load()
            request = self._request or (saved.request if saved else None)
        try:
            self._start(request or BackfillStartRequest(), planned=timer)
        except Exception as exc:
            self._start_failed(exc, "backfill_job.restart_failed")

    def _start_failed(self, exc: Exception, event: str) -> None:
        """A start nobody waits for failed: say so, and try again later
        unless the setup is what is wrong."""
        _log.error(event, error=str(exc))
        with self._lock:
            if self._alive():
                return  # someone else started it
            self._state, self._error = "failed", str(exc)
            self._cancel_restart()
            if not isinstance(exc, _SETUP_ERRORS):
                self._restart_later()

    def _restart_note(self) -> str | None:
        """When it starts again by itself (the caller holds ``_lock``)."""
        at = self._restart_at
        return None if at is None else f"It starts again by itself at {at:%H:%M} UTC."

    def pause(self, *, actor: str = APP_ACTOR, reason: str | None = None) -> BackfillStatusView:
        with self._lock:
            paused = not self._alive() and self._state == "paused"
            if not paused:
                alive = self._alive()
                if not self._cancel_restart() and not alive:
                    raise ConflictError("the backfill is not running")
                self._stop.set()
                self._state = "pausing" if alive else "paused"
                self._save("paused", self._request)
        if not paused:
            # after the stop: a state database that cannot take the row must
            # not keep the backfill going
            self._audit_after(actor, "backfill.pause", reason)
            _log.info("backfill_job.pausing")
        return self.status()

    def resume(self, *, actor: str = APP_ACTOR, reason: str | None = None) -> BackfillStatusView:
        with self._lock:
            if self._alive():
                if self._stop.is_set():
                    raise ConflictError(
                        "the backfill is still storing its last batch; try again shortly"
                    )
                raise ConflictError("the backfill is already running")
            saved = self._load()
        request = self._request or (saved.request if saved else None) or BackfillStartRequest()
        return self.start(request, actor=actor, reason=reason, action="backfill.resume")

    def retry(
        self, phases: list[str] | None, *, actor: str = APP_ACTOR, reason: str | None = None
    ) -> BackfillRetryView:
        """Give the failed units of ``phases`` (default: every phase) new
        attempts. A running backfill gets to them by itself, any other one
        on its next run."""
        ids = _phase_ids(phases)
        with self._ctx.state() as sqlite:
            bstate = self._backfill_state(sqlite)
            with sqlite.transaction():
                count = bstate.retry_failed(ids)
                self._audit(
                    sqlite, actor, "backfill.retry", reason, {"phases": ids, "units": count}
                )
        _log.info("backfill_job.retry", phases=ids, units=count)
        return BackfillRetryView(units=count, phases=ids)

    def failed_units(
        self, phases: list[str] | None, window: PageWindow
    ) -> Page[BackfillFailedUnitView]:
        """The units given up on with their last error, newest first in
        each phase."""
        from stonks.ingest.backfill.registry import all_phases

        titles = {p.phase_id: p.title for p in all_phases()}
        ids = _phase_ids(phases)
        with self._ctx.state() as sqlite:
            units, total = self._backfill_state(sqlite).failed_units(
                ids, limit=window.limit, offset=window.offset
            )
        return Page[BackfillFailedUnitView](
            items=[
                BackfillFailedUnitView(
                    phase=u.phase,
                    title=titles.get(u.phase, u.phase),
                    unit=u.key,
                    exchange=u.exchange,
                    error=u.error,
                    attempts=u.attempts,
                    crashes=u.crashes,
                    failed_at=u.failed_at,
                )
                for u in units
            ],
            total=total,
            limit=window.limit,
            offset=window.offset,
        )

    def preview(self, phase: str) -> BackfillPreviewView:
        """What the on-request ``phase`` would do. Reads the lake only."""
        from stonks.ingest.backfill.registry import select_phases
        from stonks.ingest.backfill.service import phase_preview

        try:
            with self._ctx.lake() as lake:
                found = phase_preview(lake, phase)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc
        [chosen] = select_phases([phase])
        return BackfillPreviewView(
            phase=phase,
            title=chosen.title,
            units=found.units,
            rows=found.rows,
            requests=found.requests,
            hours=found.hours,
        )

    def _backfill_state(self, sqlite: SqliteState) -> BackfillState:
        from stonks.ingest.backfill.state import BackfillState

        bstate = BackfillState(sqlite, clock=self._clock)
        if not bstate.ready():
            raise ConfigurationError(
                "the state database has no backfill tables: run `stonks db init`"
            )
        return bstate

    def _low_disk(self) -> str | None:
        from stonks.ingest.backfill.service import low_disk_problem

        return low_disk_problem(self._ctx.settings)

    def _audit(
        self,
        state: SqliteState,
        actor: str,
        action: BackfillAction,
        reason: str | None,
        details: dict[str, Any],
    ) -> None:
        AuditLog(state).record(
            actor,
            action,
            _AUDIT_TARGET,
            details={**details, **({"reason": reason} if reason else {})},
        )

    def _audit_after(self, actor: str, action: BackfillAction, reason: str | None) -> None:
        """The audit row of a pause, which is in force already: a write that
        fails is logged, never raised."""
        try:
            with self._ctx.state() as state:
                self._audit(state, actor, action, reason, {})
        except Exception as exc:
            _log.error("backfill_job.audit_failed", action=action, actor=actor, error=str(exc))

    def start_hosted(self) -> None:
        """At app start: bring the backfill back as it was, or start it when
        ``auto_start`` is on. Never raises: a backfill that cannot start
        must not keep the app down."""
        from stonks.ingest.backfill.pulse import end_stale_pulse

        end_stale_pulse(self._ctx.settings.state.path)
        cfg = self._ctx.settings.ingest.backfill
        if not cfg.run_in_app:
            return
        with self._lock:
            self._closing = False
        saved = self._load()
        desired = saved.desired if saved else None
        request = saved.request if saved else None
        with self._lock:
            self._request = request
            if desired == "paused":
                self._state = "paused"
                if saved is not None and saved.paused_by_disk is not None:
                    self._last_stop, self._detail = "disk", saved.paused_by_disk
                return
            if desired == "finished":
                self._state = "finished"
        if desired == "running" or cfg.auto_start:
            try:
                self._start(request or BackfillStartRequest())
            except Exception as exc:  # logged, the app goes on
                self._start_failed(exc, "backfill_job.autostart_failed")

    def stop_hosted(self, timeout: float = STOP_TIMEOUT_SECONDS) -> None:
        """At app stop: end the run after its batch in flight, keeping what
        it was doing so the next start resumes it."""
        with self._lock:
            self._closing = True
            self._cancel_restart()
            thread = self._thread
            if thread is None or not thread.is_alive():
                return
            self._stop.set()
        thread.join(timeout)
        if thread.is_alive():
            _log.warning("backfill_job.stop_timed_out", timeout=timeout)

    def drain_stop(self) -> bool:
        """Prepare for a restart (REQ-OPS-CD-47): end the run after its batch
        in flight, with no unit left in flight, and keep the wish
        ``running`` so the next start (or a lifted drain) carries on.
        Returns whether it was running."""
        return self.hold("drain")

    def running_thread(self) -> bool:
        with self._lock:
            return self._alive()

    def drain_restart(self) -> None:
        """The drain was lifted: start again from the saved wish once the
        stopped run has ended. Never raises."""
        self.release("drain")

    def hold(self, holder: str) -> bool:
        """Stop the run after its batch in flight for ``holder`` (``drain``,
        ``backup``, ``restore``), keeping the wish ``running``. Returns
        whether the backfill was running, about to start again, or already
        held by another holder: then :meth:`release` must follow. A backfill that was not
        running stays as it was (REQ-OPS-XC-14)."""
        with self._lock:
            pending = self._cancel_restart()
            if self._alive():
                self._stop.set()
            elif not self._holds and not pending:
                return False
            self._holds.add(holder)
        _log.info("backfill_job.held", holder=holder)
        return True

    def release(self, holder: str) -> None:
        """``holder`` is done. When no one else holds the backfill, start it
        again from the saved wish once the stopped run has ended. Never
        raises."""
        with self._lock:
            if holder not in self._holds:
                return
            self._holds.discard(holder)
            if self._holds:
                return
            self._restart_after(0.0)
        _log.info("backfill_job.released", holder=holder)

    def wait(self, timeout: float | None = None) -> bool:
        """Wait for the run to end; ``True`` once nothing runs."""
        thread = self._thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    # ---- status ------------------------------------------------------------------------

    def status_reading(self) -> Reading[BackfillStatus]:
        """The per phase counts as last read, without starting a read: the
        health report lists a slow or failed refresh as degraded (P49)."""
        return self._report.peek()

    def failure(self) -> str | None:
        """Why the backfill does not run although it should: the last run
        ended with an error, or ended by itself and starts again later
        (``None``: neither). Memory only."""
        with self._lock:
            if self._alive():
                return None
            note = self._restart_note()
            if self._state == "failed":
                why = self._error or "unknown error"
            elif note is not None:
                why = self._detail or "it stopped by itself"
            else:
                return None
            return why if note is None else f"{why.rstrip('.')}. {note}"

    def status(self) -> BackfillStatusView:

        settings = self._ctx.settings
        cfg = settings.ingest.backfill
        with self._lock:
            alive = self._alive()
            state: RunState = self._state
            if not alive and state in ("running", "pausing"):  # pragma: no cover - a race
                state = "stopped"
            if not cfg.run_in_app and not alive and state == "idle":
                state = "off"
            request = self._request
            run = {
                "started_at": self._started_at,
                "stopped_at": self._stopped_at,
                "last_stop": self._last_stop,
                "detail": self._activity if alive and self._detail is None else self._detail,
                "error": self._error,
            }
            note = self._restart_note()
            if note is not None and not alive:
                run["detail"] = f"{self._detail}. {note}" if self._detail else note
            done, failed, calls = self._counts
        budget = (request.budget if request else None) or cfg.daily_budget
        today_at = self._clock()
        reading = self._report.get(self._status_read(budget))
        note = (
            STATUS_REFRESHING
            if reading.refreshing
            else STATUS_REFRESH_FAILED.format(error=reading.error)
            if reading.error is not None
            else None
        )
        age = round(reading.age_seconds, 1) if reading.age_seconds is not None else None
        report = reading.value
        if report is None:  # the first read is still running
            return BackfillStatusView(
                state=state,
                running=alive,
                paused=state in ("paused", "pausing"),
                run_in_app=cfg.run_in_app,
                request=request,
                units_done=done,
                units_failed=failed,
                calls=calls,
                phases=[],
                today=BackfillDayView(
                    day=today_at.date(), calls=0, vendor_used=None, vendor_limit=None
                ),
                daily_budget=budget,
                calls_left=0,
                eta_days=None,
                summary_age_seconds=None,
                note=note,
                **run,
            )
        today = report.today
        eta = report.eta_days
        self._progress.refresh(report)
        return BackfillStatusView(
            state=state,
            running=alive,
            paused=state in ("paused", "pausing"),
            run_in_app=cfg.run_in_app,
            request=request,
            units_done=done,
            units_failed=failed,
            calls=calls,
            phases=[
                BackfillPhaseView(
                    phase=p.phase,
                    title=p.title,
                    listed=p.listed,
                    done=p.done,
                    failed=p.failed,
                    retry=p.retry,
                    remaining=p.remaining,
                    calls=p.calls,
                    rows=p.rows,
                    calls_left=p.calls_left,
                    fetched_at=p.fetched_at,
                    refresh_left=p.refresh_left,
                    refresh_days=p.refresh_days,
                )
                for p in report.phases
            ],
            today=BackfillDayView(
                day=today.day,
                calls=today.calls,
                vendor_used=today.vendor_used,
                vendor_limit=today.vendor_limit,
            ),
            daily_budget=report.daily_budget,
            calls_left=report.calls_left,
            eta_days=round(eta, 1) if eta != float("inf") else None,
            summary_age_seconds=age,
            note=note,
            progress=self._progress.document(),
            **run,
        )

    def _status_read(self, budget: int) -> Callable[[], BackfillStatus]:
        """The per phase counts read (run on the ``LastKnown`` thread)."""
        from stonks.ingest.backfill.service import backfill_status

        cfg = self._ctx.settings.ingest.backfill

        def read() -> BackfillStatus:
            with self._ctx.state() as sqlite:
                bstate = self._backfill_state(sqlite)
                return backfill_status(
                    bstate, cfg.model_copy(update={"daily_budget": budget}), today=self._clock()
                )

        return read

    # ---- the run -----------------------------------------------------------------------

    def _alive(self) -> bool:
        return self._thread is not None and self._thread.is_alive()

    def _launch(self, request: BackfillStartRequest) -> None:
        """Start the thread (the caller holds ``_lock``)."""
        self._stop = threading.Event()
        self._request = request
        self._state = "running"
        self._started_at = self._clock()
        self._stopped_at = None
        self._last_stop = self._detail = self._error = self._activity = None
        self._counts = (0, 0, 0)
        self._progress.begin(check_start(self._ctx.settings, request), clock=self._clock)
        # not a daemon: at exit the interpreter waits for the batch in flight
        self._thread = threading.Thread(
            target=self._work, args=(request, self._stop), name="stonks-backfill"
        )
        self._thread.start()
        _log.info("backfill_job.started", phases=request.phases, exchanges=request.exchanges)

    def _work(self, request: BackfillStartRequest, stop: threading.Event) -> None:
        began = time.monotonic()
        try:
            report = self._run(request, stop)
        except Exception as exc:
            from stonks.ingest.redact import format_exception
            from stonks.store.failures import storage_failure

            message = format_exception(exc, self._jobs.secrets() if self._jobs else ())
            _log.error("backfill_job.failed", error=message)
            with self._lock:
                self._state, self._error = "failed", storage_failure(exc) or message
                self._stopped_at = self._clock()
                if not isinstance(exc, _SETUP_ERRORS):
                    self._ended_by_itself(began)
            self._progress.end("failed")
            return
        with self._lock:
            self._last_stop, self._detail = report.stopped, report.detail
            self._counts = (report.units_done, report.units_failed, report.calls)
            self._stopped_at = self._clock()
            if report.stopped == "disk":
                self._state = "paused"
                self._save("paused", request, paused_by_disk=report.detail)
            elif report.stopped == "stopped":
                saved = self._load()
                self._state = "paused" if saved and saved.desired == "paused" else "stopped"
                if not stop.is_set():
                    self._ended_by_itself(began)
            else:
                self._state = "finished"
                self._save("finished", request)
        if report.stopped == "disk":
            self._audit_after(BACKFILL_ACTOR, "backfill.pause", report.detail)
        self._refresh_progress(force=True)
        early = report.stopped in ("stopped", "disk")
        self._progress.end("cancelled" if early else "succeeded")
        _log.info("backfill_job.ended", stopped=report.stopped, detail=report.detail)

    def _ended_by_itself(self, began: float) -> None:
        """The run ended though nobody asked it to: plan the next one (the
        caller holds ``_lock``)."""
        if time.monotonic() - began > RESTART_MAX_SECONDS:
            self._restarts = 0
        self._restart_later()

    def _beat(self, detail: str) -> None:
        """The run's heartbeat: what it does now, shown as ``detail``, and
        ``alive_at`` moved on the progress tree."""
        with self._lock:
            self._activity = detail
        self._progress.beat()

    def _refresh_progress(self, *, force: bool = False) -> None:
        """Bring the progress tree up to the stored counts (at most every
        :data:`_PROGRESS_SECONDS` unless ``force``). Never raises.

        Between batches the counts are read on the status reader's own
        thread and the tree takes the last ones read, so a slow read of
        ``backfill_units`` (up to 49 s on 2026-12-08) never holds the run.
        Only the final refresh (``force``) reads in place."""
        from stonks.ingest.backfill.service import backfill_status
        from stonks.ingest.backfill.state import BackfillState

        cfg = self._ctx.settings.ingest.backfill
        request = self._request
        budget = (request.budget if request else None) or cfg.daily_budget
        if not force:
            if not self._progress.due():
                return
            try:
                self._report.start(self._status_read(budget), fresh_for=_PROGRESS_SECONDS)
                known = self._report.peek().value
                if known is not None:
                    self._progress.refresh(known)
            except Exception as exc:  # progress never stops the backfill
                _log.warning("backfill_job.progress_failed", error=str(exc))
            return
        try:
            with self._ctx.state() as sqlite:
                report = backfill_status(
                    BackfillState(sqlite, clock=self._clock),
                    cfg.model_copy(update={"daily_budget": budget}),
                    today=self._clock(),
                )
            self._progress.refresh(report)
        except Exception as exc:  # progress never stops the backfill
            _log.warning("backfill_job.progress_failed", error=str(exc))

    def _run(self, request: BackfillStartRequest, stop: threading.Event) -> Any:
        from stonks.app.backfill_topup import default_source
        from stonks.ingest.backfill.pulse import PulseWriter
        from stonks.ingest.backfill.service import (
            build_runner,
            free_source_factory,
            make_pipeline_factory,
        )

        settings = self._ctx.settings
        cfg = settings.ingest.backfill
        phases = check_start(settings, request)
        source = (
            self._source_factory() if self._source_factory is not None else default_source(settings)
        )
        test_sleep = self._sleep

        def nap(seconds: float) -> None:
            if test_sleep is not None:
                test_sleep(seconds)
            elif seconds <= _PACE_SECONDS:
                time.sleep(seconds)  # the request pace holds even while stopping
            else:
                stop.wait(seconds)  # a stop request wakes a long wait

        pulse = PulseWriter(settings.state.path, clock=self._clock)
        pulse.start()
        try:
            # backfill units are bookkeeping: a lost mark refetches a unit
            with (
                self._ctx.lake() as lake,
                self._ctx.state(durability="normal") as sqlite,
            ):
                bstate = self._backfill_state(sqlite)
                if not {"instruments", "treasury_rates"} <= set(lake.tables()):
                    raise ConfigurationError("the lake is not migrated: run `stonks db init`")
                runner, _budget = build_runner(
                    source=source,
                    lake=lake,
                    state=bstate,
                    settings=cfg,
                    make_pipeline=make_pipeline_factory(
                        lake,
                        settings.ingest.quality,
                        settings.ensure.adjustment_tolerance,
                        clock=self._clock,
                        state_path=settings.state.path,
                    ),
                    phases=phases,
                    exchanges=request.exchanges or None,
                    daily_budget=request.budget,
                    clock=self._clock,
                    sleep=nap,
                    sources=free_source_factory(settings.sources),
                    should_stop=stop.is_set,
                    write_gate=self._lane_gate,
                    heartbeat=self._beat,
                    give_way=self._lane_wanted,
                    low_disk=self._low_disk,
                    pulse=pulse,
                )
                return runner.run()
        finally:
            pulse.end()
            _close(source)

    def _lane_wanted(self) -> bool:
        """True while other work waits for the ``lake_write`` lane, so a
        long write (a bulk day) lets it in after the chunk in hand
        (2026-12-10: short writes got 409 for hours). Never raises."""
        jobs = self._jobs
        if jobs is None:
            return False
        try:
            return jobs.lane_waiting(LAKE_WRITE_LANE) > 0
        except Exception as exc:  # the backfill goes on without giving way
            _log.warning("backfill_job.lane_count_failed", error=str(exc))
            return False

    @contextmanager
    def _lane_gate(self) -> Iterator[None]:
        """Hold the ``lake_write`` lane for one write batch. The lane is a
        queue, so jobs already waiting on it go first. A lane that is shut
        down (the app is stopping) ends the run with nothing marked.

        The wait is never silent (2026-12-08): every ``_LANE_POLL_SECONDS``
        it beats the heartbeat with how long it has waited, gives way to a
        stop request at once, and after ``lane_wait_minutes`` ends the run
        with the reason. A wait given up leaves an empty place in the
        queue: the hold, when its turn comes, returns at once."""
        from stonks.ingest.backfill.runner import StopRun

        jobs = self._jobs
        if jobs is None:
            yield
            return
        stop = self._stop
        limit = self._ctx.settings.ingest.backfill.lane_wait_minutes * 60.0
        acquired = threading.Event()
        release = threading.Event()
        refused: list[BaseException] = []

        def hold() -> None:
            acquired.set()
            release.wait()  # set already when the wait was given up

        def queue() -> None:
            try:
                # waits its turn; the gate gives up the wait on its own clock
                jobs.run_in_lane(LAKE_WRITE_LANE, hold, timeout=threading.TIMEOUT_MAX)
            except BaseException as exc:  # shut down or cancelled
                refused.append(exc)
                acquired.set()

        waiter = threading.Thread(target=queue, name="stonks-backfill-lane", daemon=True)
        waiter.start()
        began = time.monotonic()
        given_up: str | None = None
        while not acquired.wait(_LANE_POLL_SECONDS):
            waited = time.monotonic() - began
            if stop.is_set():
                given_up = "stop requested while waiting for the lake writer"
            elif waited >= limit:
                given_up = (
                    f"the lake writer stayed busy for {waited / 60:.0f} minutes "
                    "(another job holds the lake_write lane)"
                )
            if given_up is not None:
                release.set()  # a hold that starts from now returns at once
                _log.warning("backfill_job.lane_wait_given_up", reason=given_up)
                raise StopRun(given_up)
            self._beat(
                "waiting for the lake writer: another job holds the lake_write lane "
                f"({waited:.0f} s so far)"
            )
        if refused:
            raise StopRun(f"the lake writer is not taking work ({refused[0]})")
        try:
            yield
        finally:
            release.set()
            waiter.join(STOP_TIMEOUT_SECONDS)
            self._refresh_progress()

    # ---- what it was doing, kept across restarts ---------------------------------------

    def _control_path(self) -> Path:
        return Path(self._ctx.settings.state.path).parent / CONTROL_FILE

    def _save(
        self,
        desired: _Desired,
        request: BackfillStartRequest | None,
        *,
        paused_by_disk: str | None = None,
    ) -> None:
        payload = {
            "desired": desired,
            "request": request.model_dump(mode="json") if request is not None else None,
            "paused_by_disk": paused_by_disk,
            "updated_at": self._clock().isoformat(),
        }
        path = self._control_path()
        try:
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
            tmp.replace(path)
        except OSError as exc:  # the run goes on; only a restart forgets it
            _log.warning("backfill_job.control_unwritable", path=str(path), error=str(exc))

    def _load(self) -> _Saved | None:
        path = self._control_path()
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
            desired = payload["desired"]
            if desired not in ("running", "paused", "finished"):
                raise ValueError(f"unknown state {desired!r}")
            raw = payload.get("request")
            request = BackfillStartRequest.model_validate(raw) if raw is not None else None
            why = payload.get("paused_by_disk")
        except FileNotFoundError:
            return None
        except (OSError, ValueError, KeyError, TypeError) as exc:
            _log.warning("backfill_job.control_unreadable", path=str(path), error=str(exc))
            return None
        return _Saved(desired, request, str(why) if why else None)


def _phase_ids(phases: list[str] | None) -> list[str] | None:
    """The phase ids asked for, checked (``None``: every phase)."""
    from stonks.ingest.backfill.registry import select_phases

    if not phases:
        return None
    try:
        return [p.phase_id for p in select_phases(phases)]
    except ValueError as exc:
        raise ValidationError(str(exc)) from exc


def calls_detail(report: BackfillStatus) -> str:
    """The running phase's detail: the calls the daily budget still allows
    today, then the calls the whole fill still needs, kept apart."""
    return (
        f"{report.calls_left_today:,} of {report.daily_budget:,} calls left today, "
        f"about {report.calls_left:,} calls left in all"
    )


class _PhaseProgress:
    """The backfill's progress tree: one step per phase of the run, in run
    order, counted in units (done plus failed of all units), the running
    phase's detail the calls left today. Thread safe."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._tracker: ProgressTracker | None = None
        self._phases: list[str] = []
        self._open: dict[str, StepHandle] = {}
        self._finished: set[str] = set()
        self._last = float("-inf")

    def begin(self, phases: list[str], *, clock: Callable[[], datetime]) -> None:
        with self._lock:
            tracker = ProgressTracker(clock=_Clock(clock), label="Backfill")
            tracker.start()
            self._tracker, self._phases = tracker, list(phases)
            self._open, self._finished, self._last = {}, set(), float("-inf")

    def due(self) -> bool:
        return time.monotonic() - self._last >= _PROGRESS_SECONDS

    def beat(self) -> None:
        """The run is alive: moves ``alive_at`` only."""
        with self._lock:
            tracker = self._tracker
        if tracker is not None:
            tracker.beat()

    def refresh(self, report: BackfillStatus) -> None:
        with self._lock:
            tracker = self._tracker
            if tracker is None or tracker.root.status in ("done", "failed", "cancelled"):
                return
            self._last = time.monotonic()
            by_id = {p.phase: p for p in report.phases}
            ours = [by_id[pid] for pid in self._phases if pid in by_id]
            tracker.root.plan([(p.phase, p.title, 1) for p in ours])
            detail = calls_detail(report)
            running = False
            for p in ours:
                if p.phase in self._finished:
                    continue
                total = p.done + p.failed + p.retry + p.remaining
                finished = p.done + p.failed
                complete = p.listed and p.remaining == 0 and p.retry == 0
                if not complete and running:
                    continue  # later phases wait their turn
                handle = self._open.get(p.phase)
                if handle is None:
                    handle = tracker.root.child(p.phase, p.title, unit="unit")
                    self._open[p.phase] = handle
                handle.update(done=finished, total=total if p.listed else None, detail=detail)
                if complete:
                    handle.finish("done")
                    self._finished.add(p.phase)
                else:
                    running = True

    def end(self, outcome: Literal["succeeded", "failed", "cancelled"]) -> None:
        with self._lock:
            if self._tracker is not None:
                self._tracker.freeze(outcome)

    def document(self) -> JobProgress | None:
        with self._lock:
            tracker = self._tracker
        if tracker is None:
            return None
        return JobProgress.model_validate(tracker.snapshot())


class _Clock:
    """The service's ``() -> datetime`` clock as a ``core.clock.Clock``."""

    def __init__(self, now: Callable[[], datetime]) -> None:
        self._now = now

    def now(self) -> datetime:
        when = self._now()
        return when if when.tzinfo is not None else when.replace(tzinfo=UTC)
