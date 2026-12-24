"""The engine crash limit (REQ-ADV-PROC-9).

An engine that crashes again and again must not keep trading on restart.
When ``[engine] crash_limit`` runs (default 3) crashed or failed within
``crash_window_minutes`` (default 10), the next start:

1. refuses to run (:class:`EngineCrashLoopError`, exit code 5), so no
   automatic start (the scheduler's ``engine_start``, a supervisor) brings
   it back;
2. opens a portfolio ``operational`` halt (all new orders) on every engine
   book, so even a later start sends nothing until a person clears it;
3. alerts the admins once, when the halts are new;
4. writes a ``crash_limit`` row to the engine history.

The count reads ``engine_runs`` of the same mode, so a replay's crashes
never stop the live engine.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from stonks.engine.history import ENGINE_ACTOR, EngineHistory
from stonks.logging import get_logger
from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.notify.events import Event

_log = get_logger("stonks.engine.crash_guard")

Publish = Callable[["Event"], object]

#: Statuses that count as a crash: killed (found ``running``) or ended
#: by an error.
CRASH_STATUSES: tuple[str, ...] = ("crashed", "failed")


class EngineCrashLoopError(RuntimeError):
    """The engine crashed too often in a short time and will not start."""


@dataclass(frozen=True)
class CrashLimit:
    limit: int = 3
    window: timedelta = timedelta(minutes=10)


def recent_crashes(
    state: SqliteState, now: datetime, window: timedelta, *, mode: str = "live"
) -> int:
    """Runs of ``mode`` that crashed or failed and started within ``window``
    before ``now``."""
    since = (now.astimezone(UTC) if now.tzinfo else now.replace(tzinfo=UTC)) - window
    marks = ",".join("?" for _ in CRASH_STATUSES)
    rows = state.sql(
        f"SELECT started_at FROM engine_runs WHERE mode = ? AND status IN ({marks})",
        [mode, *CRASH_STATUSES],
    )
    count = 0
    for row in rows:
        try:
            started = datetime.fromisoformat(str(row["started_at"]))
        except ValueError:
            continue
        if started.tzinfo is None:
            started = started.replace(tzinfo=UTC)
        if started >= since:
            count += 1
    return count


def check_crash_limit(
    state: SqliteState,
    portfolio_ids: Sequence[str],
    *,
    now: datetime,
    limit: CrashLimit,
    mode: str = "live",
    notify: bool = True,
    publish: Publish | None = None,
) -> None:
    """Raise :class:`EngineCrashLoopError` when the crash limit is reached,
    after halting the books, alerting the admins and writing the history."""
    from stonks.production.halts import escalate_halt, trip_halt

    crashes = recent_crashes(state, now, limit.window, mode=mode)
    if crashes < limit.limit:
        return
    minutes = limit.window / timedelta(minutes=1)
    reason = (
        f"the intraday engine crashed {crashes} times in {minutes:g} minutes."
        " It stays stopped until an admin checks it and clears this halt"
    )
    created: list[int] = []
    for portfolio_id in dict.fromkeys(portfolio_ids):
        halt, new = trip_halt(
            state,
            "operational",
            reason=reason,
            actor=ENGINE_ACTOR,
            scope="portfolio",
            portfolio_id=portfolio_id,
            halt="all",
            on=now.date(),
        )
        if not new and halt.halt != "all":  # a buys-only halt of the kind was open
            halt = escalate_halt(state, halt.id, actor=ENGINE_ACTOR, reason=reason)
            new = True
        if new:
            created.append(halt.id)
    EngineHistory(state).record(
        "crash_limit",
        actor=ENGINE_ACTOR,
        reason=reason,
        at=now,
        details={"crashes": crashes, "halts": created, "portfolios": list(portfolio_ids)},
    )
    _log.error("engine.crash_limit", crashes=crashes, halts=created)
    if created and notify:
        _alert_admins(state, reason, publish)
    raise EngineCrashLoopError(reason)


def _alert_admins(state: SqliteState, reason: str, publish: Publish | None) -> None:
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    event = Event(
        category="risk",
        level="error",
        title="The intraday engine stopped after repeated crashes",
        body=reason[0].upper() + reason[1:] + ".",
        audience=Audience.admins(),
        dedupe_key=f"engine-crash-limit:{datetime.now(UTC):%Y%m%d%H%M}",
        deep_link="/live",
    )
    try:
        (publish or configured_router(state).publish)(event)
    except Exception as exc:  # the halts are in force; the alert is best effort
        _log.error("engine.crash_limit_notify_failed", error=str(exc))
