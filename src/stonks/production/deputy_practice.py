"""The deputy's yearly practice (REQ-OPS-ABS-6): the record and its check.

An admin arranges it on one paper portfolio. The deputy starts it, follows
the printed page (``docs/runbooks/owner-away.md``), stops that portfolio from
their own account and writes down what was unclear. The day and the seconds
from the start to the stop are kept. :func:`practice_check` warns on the
health report while real money trades and no practice was finished for
``[production.health] deputy_practice_days``. It names no person and never
opens a halt.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from stonks.config import HealthConfig
from stonks.production.health import HealthCheck
from stonks.production.live.real_money import real_money_portfolios
from stonks.store.state import SqliteState

PracticeStatus = Literal["arranged", "started", "stopped", "done", "called_off"]
_OPEN = "('arranged', 'started', 'stopped')"


class PracticeError(ValueError):
    """The step does not fit the practice as it stands, in plain words."""


@dataclass(frozen=True)
class Practice:
    id: int
    status: PracticeStatus
    portfolio_id: str
    arranged_by: str
    arranged_at: str
    deputy: str | None
    started_at: str | None
    stopped_at: str | None
    seconds: float | None
    halt_id: int | None
    unclear: str | None
    finished_at: str | None


def _stamp(now: datetime) -> str:
    return now.astimezone(UTC).isoformat()


def list_practices(state: SqliteState) -> list[Practice]:
    """Every practice, newest first."""
    rows = state.sql("SELECT * FROM deputy_practices ORDER BY id DESC")
    return [Practice(**dict(r)) for r in rows]


def open_practice(state: SqliteState) -> Practice | None:
    rows = state.sql(f"SELECT * FROM deputy_practices WHERE status IN {_OPEN}")
    return Practice(**dict(rows[0])) if rows else None


def _step(state: SqliteState, needs: tuple[PracticeStatus, ...], **changes: Any) -> Practice:
    """Move the open practice on, when it stands at one of ``needs``."""
    practice = open_practice(state)
    if practice is None:
        raise PracticeError("no practice is waiting. An admin arranges one first")
    if practice.status not in needs:
        raise PracticeError(f"the practice is {practice.status}, so this step does not fit now")
    sets = ", ".join(f"{name} = ?" for name in changes)
    cur = state.execute(
        f"UPDATE deputy_practices SET {sets} WHERE id = ? AND status = ?",
        [*changes.values(), practice.id, practice.status],
    )
    if cur.rowcount != 1:
        raise PracticeError("someone else moved the practice on. Read it again")
    return next(p for p in list_practices(state) if p.id == practice.id)


def arrange(state: SqliteState, portfolio_id: str, *, actor: str, now: datetime) -> Practice:
    try:
        state.execute(
            "INSERT INTO deputy_practices (status, portfolio_id, arranged_by, arranged_at)"
            " VALUES ('arranged', ?, ?, ?)",
            [portfolio_id, actor, _stamp(now)],
        )
    except sqlite3.IntegrityError as exc:
        raise PracticeError("a practice is already waiting") from exc
    practice = open_practice(state)
    assert practice is not None
    return practice


def call_off(state: SqliteState, *, now: datetime) -> Practice:
    """An admin ends a practice nobody finished. A stop it made stays on."""
    return _step(
        state,
        ("arranged", "started", "stopped"),
        status="called_off",
        finished_at=_stamp(now),
    )


def start(state: SqliteState, *, actor: str, now: datetime) -> Practice:
    return _step(state, ("arranged",), status="started", deputy=actor, started_at=_stamp(now))


def _own(state: SqliteState, actor: str) -> Practice | None:
    practice = open_practice(state)
    if practice is not None and practice.deputy not in (None, actor):
        raise PracticeError("another deputy started this practice")
    return practice


def record_stop(state: SqliteState, halt_id: int, *, actor: str, now: datetime) -> Practice:
    practice = _own(state, actor)
    began = practice.started_at if practice is not None else None
    seconds = (now - datetime.fromisoformat(began)).total_seconds() if began else None
    return _step(
        state,
        ("started",),
        status="stopped",
        stopped_at=_stamp(now),
        seconds=None if seconds is None else round(max(0.0, seconds), 1),
        halt_id=halt_id,
    )


def finish(state: SqliteState, unclear: str, *, actor: str, now: datetime) -> Practice:
    _own(state, actor)
    return _step(
        state, ("stopped",), status="done", unclear=unclear.strip(), finished_at=_stamp(now)
    )


def practice_check(
    state: SqliteState, settings: Any, config: HealthConfig, now: datetime
) -> HealthCheck:
    """``deputy_practice``: a warning, never a failure or a halt."""
    name = "deputy_practice"
    if not real_money_portfolios(state, settings):
        return HealthCheck(name, True, "no portfolio trades real money, so no practice is due")
    rows = state.sql("SELECT MAX(finished_at) AS at FROM deputy_practices WHERE status = 'done'")
    last = datetime.fromisoformat(rows[0]["at"]) if rows and rows[0]["at"] else None
    if last is None:
        detail = "the deputy has never practised stopping a paper portfolio"
        return HealthCheck(name, False, detail, warning=True, alert_key="never")
    due = last + timedelta(days=config.deputy_practice_days)
    if now > due:
        detail = f"the deputy last practised on {last:%Y-%m-%d}, so a new practice is due"
        return HealthCheck(name, False, detail, warning=True, alert_key="due")
    detail = f"the deputy practised on {last:%Y-%m-%d}, next practice due {due:%Y-%m-%d}"
    return HealthCheck(name, True, detail)
