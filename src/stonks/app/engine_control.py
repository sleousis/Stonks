"""Start, stop and read the intraday engine from the console and the API
(REQ-ADV-PROC-7) and its history (REQ-ADV-IMON-12).

Admins only (``operations.run``). Every start and stop needs a reason. It
is written to the engine history and the audit log with the person, and
handed to the engine process through its control folder, so the process's
own ``start`` and ``stop`` rows name the person too.

A start goes the same way as the scheduler's ``engine_start``: a session on
a thread of the app (:mod:`stonks.app.engine_host`), or with ``[engine]
run_in_app`` off one detached ``python -m stonks.engine run``
(:mod:`stonks.engine.control`).
It is refused while the engine is off, has no books, already runs, on a
day the market is closed, and after the crash limit (REQ-ADV-PROC-9). A
stop asks the running process to stop and returns at once. The console
reads the status again to see it end.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, date, datetime, timedelta
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts import Scope
from stonks.accounts.audit import AuditLog
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.serialize import UtcText
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.engine.history import EngineHistory
from stonks.logging import get_logger

_log = get_logger("stonks.app.engine_control")


class EngineRunView(BaseModel):
    id: str
    session_date: date
    mode: str
    #: ``running``, ``stopped``, ``failed`` or ``crashed``.
    status: str
    started_at: UtcText
    finished_at: UtcText | None = None
    error: str | None = None


class EngineControlView(BaseModel):
    #: ``[engine] enabled``.
    enabled: bool
    #: An engine process holds the lock now.
    running: bool
    books: int
    latest_run: EngineRunView | None = None
    #: Crashed or failed live runs inside the crash window.
    recent_crashes: int
    crash_limit: int
    crash_window_minutes: float
    #: Starts are refused until the window passes (and halts need clearing).
    crash_limit_reached: bool


class EngineControlRequest(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


class EngineEventView(BaseModel):
    id: int
    at: str
    #: ``start``, ``stop``, ``start_request``, ``stop_request``, ``crash``,
    #: ``crash_limit``, ``flatten`` or ``halt``.
    kind: str
    actor: str
    reason: str
    run_id: str | None = None
    book_id: str | None = None
    portfolio_id: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class EngineHistoryView(BaseModel):
    items: list[EngineEventView]
    #: Pass as ``before_id`` for older rows (``None``: no more).
    next_before_id: int | None = None


Launcher = Callable[[], Any]


class EngineControlService:
    def __init__(
        self,
        context: AppContext,
        *,
        launcher: Launcher | None = None,
        now: Callable[[], datetime] | None = None,
    ) -> None:
        self._ctx = context
        self._launcher = launcher
        self._now = now or (lambda: datetime.now(UTC))

    # ---- reads ---------------------------------------------------------------------

    def status(self, who: Principal | Scope) -> EngineControlView:
        _require(who)
        return self._view()

    def history(
        self, who: Principal | Scope, *, limit: int = 50, before_id: int | None = None
    ) -> EngineHistoryView:
        _require(who)
        with self._ctx.state() as state:
            rows = EngineHistory(state).list(limit=limit + 1, before_id=before_id)
        more = len(rows) > limit
        rows = rows[:limit]
        return EngineHistoryView(
            items=[EngineEventView(**r.__dict__) for r in rows],
            next_before_id=rows[-1].id if more and rows else None,
        )

    # ---- writes --------------------------------------------------------------------

    def start(
        self, who: Principal | Scope, request: EngineControlRequest, *, ip: str | None = None
    ) -> EngineControlView:
        scope = _require(who)
        from stonks.engine.book_checks import config_problem
        from stonks.engine.crash_guard import recent_crashes
        from stonks.engine.process import session_window

        cfg = self._ctx.settings.engine
        if not cfg.enabled:
            raise ConflictError(
                "intraday trading is off: an admin turns it on in System settings first"
            )
        if not cfg.books:
            raise ConflictError(
                "no portfolio trades during the day yet: set one up on a paper portfolio's page"
            )
        if not self._ctx.settings.streaming.enabled:
            raise ConflictError(
                "real-time prices are off: an admin turns them on in System settings first"
            )
        control = self._control()
        if control.running():
            raise ConflictError("the engine already runs")
        session = self._now().date()
        if session_window(cfg.calendar, session) is None:
            raise ConflictError(f"{session} is not a trading day on {cfg.calendar}")
        if self._launcher is None and cfg.run_in_app:
            from stonks.engine.control import hosted_launcher

            if hosted_launcher() is None:
                # REQ-ADV-STREAM-13: never a second lake writer beside the app
                raise ConflictError(
                    "the engine runs inside the app, and the app has not taken it on yet."
                    " Restart the app with run_in_app on"
                )
        window = timedelta(minutes=cfg.crash_window_minutes)
        with self._ctx.state() as state:
            crashes = recent_crashes(state, self._now(), window)
            if crashes >= cfg.crash_limit:
                raise ConflictError(
                    f"the engine crashed {crashes} times in {cfg.crash_window_minutes:g}"
                    " minutes. Find the cause, clear its halts and try again after the window"
                )
            if problem := config_problem(self._ctx.settings, state):
                # the process would refuse its books and exit (REQ-ADV-ENGINE-12)
                raise ConflictError(f"the engine did not start. {problem}")
            self._record(state, scope, "start", request.reason, ip, {"session": str(session)})
        control.request_start(request.reason, actor=scope.actor)
        launcher = self._launcher() if self._launcher is not None else _default_launcher()
        result = launcher.launch(control, session)
        _log.warning("engine.start_requested", actor=scope.actor, pid=result.pid)
        return self._view()

    def stop(
        self, who: Principal | Scope, request: EngineControlRequest, *, ip: str | None = None
    ) -> EngineControlView:
        scope = _require(who)
        control = self._control()
        if not control.running():
            raise ConflictError("the engine is not running")
        with self._ctx.state() as state:
            self._record(state, scope, "stop", request.reason, ip, {})
        control.request_stop(request.reason, actor=scope.actor)
        _log.warning("engine.stop_requested", actor=scope.actor)
        return self._view()

    # ---- internals -----------------------------------------------------------------

    def _record(
        self,
        state: Any,
        scope: Scope,
        what: str,
        reason: str,
        ip: str | None,
        details: dict[str, Any],
    ) -> None:
        with state.transaction():
            EngineHistory(state).record(
                "start_request" if what == "start" else "stop_request",
                actor=scope.actor,
                reason=reason,
                details=details,
            )
            AuditLog(state).record(
                scope.actor,
                f"engine.{what}",
                "engine",
                "default",
                details={"reason": reason, **details},
                ip=ip,
            )

    def _control(self) -> Any:
        from stonks.engine.control import EngineControl
        from stonks.engine.settings import control_dir_for

        settings = self._ctx.settings
        return EngineControl(control_dir_for(settings.engine, settings.state.path))

    def _view(self) -> EngineControlView:
        from stonks.engine.crash_guard import recent_crashes
        from stonks.engine.recovery import EngineRuns

        cfg = self._ctx.settings.engine
        with self._ctx.state() as state:
            latest = EngineRuns(state).latest()
            crashes = recent_crashes(
                state, self._now(), timedelta(minutes=cfg.crash_window_minutes)
            )
        return EngineControlView(
            enabled=cfg.enabled,
            running=self._control().running(),
            books=len(cfg.books),
            latest_run=EngineRunView(
                id=latest.id,
                session_date=latest.session_date,
                mode=latest.mode,
                status=latest.status,
                started_at=latest.started_at,
                finished_at=latest.finished_at,
                error=latest.error,
            )
            if latest is not None
            else None,
            recent_crashes=crashes,
            crash_limit=cfg.crash_limit,
            crash_window_minutes=cfg.crash_window_minutes,
            crash_limit_reached=crashes >= cfg.crash_limit,
        )


def _default_launcher() -> Any:
    from stonks.scheduling.jobs import engine_launcher

    return engine_launcher()


def _require(who: Principal | Scope) -> Scope:
    if isinstance(who, Principal):
        require(who, Permission.OPERATIONS_RUN)
        return who.scope
    return who
