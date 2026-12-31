"""ScreenAlertService: a saved screen that runs on a schedule and tells you
about names that newly match, and about names that drop out when you ask
for it (roadmap 23.17, REQ-UNIV-SALRT-6).

The ``screen_alerts`` scheduler job runs every due alert after the prices
are ingested (:mod:`stonks.screener.alerts`) and sends what it finds
through the notification router, in the ``screen_alert`` category. Your
channels, quiet hours and the category switch in Settings apply. It only
notifies: nothing is traded.

- Every call is scoped to the caller: another person's screen reads as
  missing (404), admins included.
- Reading needs ``data.read``. Turning an alert on, changing it and
  turning it off need ``notifications.manage`` (like price alerts).
- A person holds at most ``[screener] max_alerts`` alerts (409 over it).
- Running every alert now is an operator action (``operations.run``). The
  API runs it as the ``screen_alerts_run`` job, which the scheduler's API
  backend waits for. One slow screen is cut off after ``alert_seconds``
  and the whole run after ``alert_run_seconds``.
"""

from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Callable, Sequence
from contextlib import nullcontext
from datetime import UTC, date, datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from stonks.accounts.audit import iso_now
from stonks.app.context import AppContext
from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.app.pagination import Page
from stonks.app.serialize import UtcDatetime
from stonks.app.undo import put_back
from stonks.app.universe_access import UniverseAccess
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.timebox import TimeLimitExceeded, time_limit
from stonks.notify.events import Event
from stonks.screener import ScreenSpec, run_screen
from stonks.screener.alerts import (
    ScreenAlertRule,
    ScreenAlertRunSummary,
    may_alert,
    run_screen_alerts,
)
from stonks.screener.settings import ScreenerSettings
from stonks.store.state import SqliteState
from stonks.store.undo import delete_for_undo

Cadence = Literal["daily", "weekly"]

#: The background job that runs every due alert of every person.
SCREEN_ALERTS_JOB = "screen_alerts_run"


class ScreenAlertView(BaseModel):
    screen_id: str
    screen_name: str
    enabled: bool
    cadence: Cadence
    #: Weekly alerts: the day they run, 0 = Monday.
    weekday: int | None
    #: The last day the alert ran on (``None``: not yet, the first run sets
    #: the baseline and sends nothing).
    last_as_of: date | None
    #: When the alert last ran, whether it worked or failed.
    last_run_at: UtcDatetime | None = None
    #: Why the last run failed, if it did.
    last_error: str | None
    #: Runs in a row that failed. The third tells you once in the feed.
    failures: int = 0
    #: Why the alert does not run now (your account or your role), else null
    #: (REQ-UNIV-SALRT-9).
    paused: str | None = None
    #: Names the screen matched on its last run.
    matched: int
    #: Also tells you about names that left the screen.
    notify_dropped: bool = False
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ScreenAlertSet(BaseModel):
    """Turn an alert on for one of your saved screens, or change it."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    cadence: Cadence = "daily"
    weekday: int | None = Field(
        default=None, ge=0, le=6, description="Weekly: the day it runs, 0 = Monday."
    )
    notify_dropped: bool | None = Field(
        default=None,
        description="Also tell you about names that drop out of the screen. Left out: a new"
        " alert starts with it off, an existing one keeps its setting.",
    )

    @model_validator(mode="after")
    def _weekday(self) -> Self:
        if self.cadence == "weekly" and self.weekday is None:
            raise ValueError("a weekly alert needs a weekday (0 = Monday)")
        if self.cadence == "daily" and self.weekday is not None:
            raise ValueError("a daily alert takes no weekday")
        return self


class ScreenAlertEventView(BaseModel):
    id: int
    screen_id: str
    screen_name: str | None
    as_of: date
    #: The names that newly matched.
    tickers: list[str]
    #: The names that left the screen, when the alert reports them.
    dropped: list[str] = []
    #: Names the screen matched in all that day.
    matched: int
    created_at: UtcDatetime


class ScreenAlertRunView(BaseModel):
    as_of: date
    alerts: int
    ran: int
    baselines: int
    fired: int
    published: int
    failed: int


#: Said on the alert of a person whose role cannot manage alerts.
PAUSED_ROLE = "This alert does not run, because your role can no longer manage alerts."
#: Said on the alert of a disabled person.
PAUSED_ACCOUNT = "This alert does not run, because the account is disabled."


def _paused(r: dict[str, Any]) -> str | None:
    if r.get("owner_status") not in (None, "active"):
        return PAUSED_ACCOUNT
    if not may_alert(r.get("owner_role")):
        return PAUSED_ROLE
    return None


def _view(row: sqlite3.Row) -> ScreenAlertView:
    r = dict(row)
    run_at = r.get("last_run_at")
    return ScreenAlertView(
        screen_id=r["screen_id"],
        screen_name=r["screen_name"],
        enabled=bool(r["enabled"]),
        cadence=r["cadence"],
        weekday=r["weekday"],
        last_as_of=date.fromisoformat(r["last_as_of"]) if r["last_as_of"] else None,
        last_run_at=datetime.fromisoformat(run_at) if run_at else None,
        last_error=r["last_error"],
        failures=int(r.get("failures") or 0),
        paused=_paused(r),
        matched=int(r["matched"]),
        notify_dropped=bool(r["notify_dropped"]),
        created_at=datetime.fromisoformat(r["created_at"]),
        updated_at=datetime.fromisoformat(r["updated_at"]),
    )


_SELECT = (
    "SELECT a.*, s.name AS screen_name, u.role AS owner_role, u.status AS owner_status,"
    " (SELECT COUNT(*) FROM screen_alert_matches m WHERE m.screen_id = a.screen_id) AS matched"
    " FROM screen_alerts a JOIN screens s ON s.id = a.screen_id"
    " JOIN users u ON u.id = a.owner_id"
)


class ScreenTooSlow(ValueError):
    """One alert's screen passed its time limit. Its message becomes the
    alert's ``last_error``."""

    def __init__(self, seconds: float) -> None:
        super().__init__(
            f"This screen took longer than {seconds:g} seconds and was stopped. "
            "Narrow it with sectors, exchanges or a universe."
        )


class ScreenAlertService:
    def __init__(
        self,
        context: AppContext,
        runner: JobRunner | None = None,
        *,
        publisher: Callable[[SqliteState], Callable[[Event], Any]] | None = None,
        clock: Callable[[], datetime] | None = None,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._ctx = context
        self._runner = runner
        if runner is not None:
            # an operator job; each alert runs once per day, so a rerun is safe
            runner.register(
                SCREEN_ALERTS_JOB,
                self._handle_run,
                cancellable=True,
                operation=True,
                restart="rerun",
            )
        self._publisher = publisher
        self._clock = clock or (lambda: datetime.now(UTC))
        self._monotonic = monotonic

    # ---- alerts ------------------------------------------------------------------------

    def list(self, principal: Principal) -> list[ScreenAlertView]:
        """Your screen alerts, oldest first."""
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            rows = state.sql(
                f"{_SELECT} WHERE a.owner_id = ? ORDER BY a.created_at, a.screen_id",
                [principal.user_id],
            )
        return [_view(r) for r in rows]

    def get(self, principal: Principal, screen_id: str) -> ScreenAlertView:
        require(principal, Permission.READ)
        with self._ctx.state() as state:
            return self._alert(state, principal, screen_id)

    def set(self, principal: Principal, screen_id: str, body: ScreenAlertSet) -> ScreenAlertView:
        """Turn the alert on (or change it). The matches it has seen stay, so
        changing the cadence does not alert about every name again."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        now = iso_now()
        if body.enabled:
            from stonks.quotas.service import quotas_for

            with self._ctx.state() as state:
                on = state.sql(
                    "SELECT 1 FROM screen_alerts WHERE screen_id = ? AND owner_id = ?"
                    " AND enabled = 1",
                    [screen_id, principal.user_id],
                )
            if not on:
                quotas_for(self._ctx).check(principal.user_id, "screen_alerts_active")
        with self._ctx.state() as state, state.transaction():
            self._screen(state, principal, screen_id)
            self._check_cap(state, principal, screen_id)
            state.execute(
                "INSERT INTO screen_alerts (screen_id, owner_id, enabled, cadence, weekday,"
                " created_at, updated_at, notify_dropped)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, COALESCE(?, 0))"
                " ON CONFLICT (screen_id) DO UPDATE SET enabled = excluded.enabled,"
                " cadence = excluded.cadence, weekday = excluded.weekday,"
                " updated_at = excluded.updated_at,"
                " notify_dropped = COALESCE(?, screen_alerts.notify_dropped)",
                [
                    screen_id,
                    principal.user_id,
                    int(body.enabled),
                    body.cadence,
                    body.weekday,
                    now,
                    now,
                    body.notify_dropped,
                    body.notify_dropped,
                ],
            )
            return self._alert(state, principal, screen_id)

    def delete(self, principal: Principal, screen_id: str) -> None:
        """Turn the alert off for good: its matches go too, so a new alert
        starts from a fresh baseline. Past events stay in the history."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        with self._ctx.state() as state, state.transaction():
            self._alert(state, principal, screen_id)
            delete_for_undo(
                state,
                principal.user_id,
                "screen_alert",
                screen_id,
                table="screen_alerts",
                column="screen_id",
            )

    def restore(self, principal: Principal, screen_id: str) -> ScreenAlertView:
        """Put an alert you just removed back, with the names it already
        knows, so it does not start over (REQ-UX-SAFE-9)."""
        require(principal, Permission.NOTIFICATIONS_MANAGE)
        with self._ctx.state() as state, state.transaction():
            put_back(
                state,
                principal,
                "screen_alert",
                screen_id,
                taken="this screen has a new alert, or the screen is gone",
            )
            return self._alert(state, principal, screen_id)

    def events(
        self, principal: Principal, *, screen_id: str | None, limit: int, offset: int
    ) -> Page[ScreenAlertEventView]:
        """When your screens found new names or lost some, newest first."""
        require(principal, Permission.READ)
        where = "e.owner_id = ?"
        params: list[Any] = [principal.user_id]
        if screen_id is not None:
            where += " AND e.screen_id = ?"
            params.append(screen_id)
        with self._ctx.state() as state:
            total = int(
                state.sql(f"SELECT COUNT(*) FROM screen_alert_events e WHERE {where}", params)[0][0]
            )
            rows = state.sql(
                "SELECT e.*, s.name AS screen_name FROM screen_alert_events e"
                f" LEFT JOIN screens s ON s.id = e.screen_id WHERE {where}"
                " ORDER BY e.id DESC LIMIT ? OFFSET ?",
                [*params, limit, offset],
            )
        items = [
            ScreenAlertEventView(
                id=r["id"],
                screen_id=r["screen_id"],
                screen_name=r["screen_name"],
                as_of=date.fromisoformat(r["as_of"]),
                tickers=list(json.loads(r["tickers_json"])),
                dropped=list(json.loads(r["dropped_json"])),
                matched=int(r["matched"]),
                created_at=datetime.fromisoformat(r["created_at"]),
            )
            for r in rows
        ]
        return Page[ScreenAlertEventView](items=items, total=total, limit=limit, offset=offset)

    # ---- the run -----------------------------------------------------------------------

    def evaluate(
        self,
        principal: Principal | None = None,
        as_of: date | None = None,
        *,
        job: JobContext | None = None,
    ) -> ScreenAlertRunSummary:
        """Run every due alert of every person now (the scheduler job, or an
        operator). ``principal=None`` is in-process. One screen stops after
        ``alert_seconds`` and the run after ``alert_run_seconds``. A cancel
        of ``job`` stops the query that is running."""
        if principal is not None:
            require(principal, Permission.OPERATIONS_RUN)
        now = self._clock()
        day = as_of or now.date()
        settings = self._settings()
        with self._ctx.state() as state, self._ctx.lake() as lake:

            def run(spec: ScreenSpec, on: date) -> Sequence[str]:
                try:
                    with time_limit(settings.alert_seconds, lake.interrupt):
                        result = run_screen(lake, spec, on, max_candidates=settings.max_candidates)
                except TimeLimitExceeded:
                    raise ScreenTooSlow(settings.alert_seconds) from None
                return [row.ticker for row in result.rows]

            with job.interrupting(lake.interrupt) if job is not None else nullcontext():
                return run_screen_alerts(
                    state,
                    as_of=day,
                    run=run,
                    publish=self._publish(state),
                    now=now,
                    allowed=self._may_read,
                    run_seconds=settings.alert_run_seconds,
                    monotonic=self._monotonic,
                    is_session=self._is_session(),
                )

    def _is_session(self) -> Callable[[date], bool]:
        """Trading days of the calendar the ``screen_alerts`` job runs on
        (REQ-NOTIF-SCREEN-6): a weekly alert moves off a holiday."""
        from stonks.scheduling.calendar import US_CALENDAR, get_calendar

        name = US_CALENDAR
        scheduler = getattr(self._ctx.settings, "scheduler", None)
        for job in getattr(scheduler, "jobs", None) or []:
            if job.name == "screen_alerts" and getattr(job.trigger, "calendar", None):
                name = job.trigger.calendar
        return get_calendar(name).is_trading_day

    def _may_read(self, rule: ScreenAlertRule) -> None:
        """The screen's owner must still be able to read the universe it
        starts from (REQ-UNIV-OPEN-5)."""
        if rule.spec.universe_id is not None:
            UniverseAccess(self._ctx).check_user(rule.owner_id, rule.spec.universe_id)

    def submit(self, principal: Principal, as_of: date | None = None) -> Job:
        """Queue the run of every due alert as a background job."""
        require(principal, Permission.OPERATIONS_RUN)
        if self._runner is None:
            raise ConflictError("the alert run needs the job runner")
        day = as_of or self._clock().date()
        return self._runner.submit(
            SCREEN_ALERTS_JOB, {"as_of": day.isoformat()}, owner_id=principal.user_id
        )

    def _handle_run(self, params: dict[str, Any], ctx: JobContext) -> ScreenAlertRunView:
        day = date.fromisoformat(params["as_of"])
        return ScreenAlertRunView(as_of=day, **self.evaluate(as_of=day, job=ctx).as_dict())

    def _publish(self, state: SqliteState) -> Callable[[Event], Any]:
        if self._publisher is not None:
            return self._publisher(state)
        from stonks.notify.router import configured_router

        return configured_router(state).publish

    def _settings(self) -> ScreenerSettings:
        return getattr(self._ctx.settings, "screener", None) or ScreenerSettings()

    # ---- helpers -----------------------------------------------------------------------

    def _check_cap(self, state: SqliteState, principal: Principal, screen_id: str) -> None:
        """409 when a new alert would pass ``max_alerts``. Changing one the
        person already has always works."""
        held = {
            r["screen_id"]
            for r in state.sql(
                "SELECT screen_id FROM screen_alerts WHERE owner_id = ?", [principal.user_id]
            )
        }
        cap = self._settings().max_alerts
        if screen_id not in held and len(held) >= cap:
            raise ConflictError(
                f"you have {len(held)} screen alerts and can keep at most {cap}. Remove one first"
            )

    @staticmethod
    def _screen(state: SqliteState, principal: Principal, screen_id: str) -> None:
        rows = state.sql(
            "SELECT 1 FROM screens WHERE id = ? AND owner_id = ?", [screen_id, principal.user_id]
        )
        if not rows:
            raise NotFoundError(f"no screen with id {screen_id!r}")

    @staticmethod
    def _alert(state: SqliteState, principal: Principal, screen_id: str) -> ScreenAlertView:
        rows = state.sql(
            f"{_SELECT} WHERE a.screen_id = ? AND a.owner_id = ?", [screen_id, principal.user_id]
        )
        if not rows:
            raise NotFoundError(f"no alert on screen {screen_id!r}")
        return _view(rows[0])
