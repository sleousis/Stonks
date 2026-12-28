"""Time off: hold a real-money book's new entries until its owner confirms
(REQ-EXEC-DOWN-6).

When Stonks was off for at least one full trading session, the world
moved on without it: stops may have filled, prices gapped, a strategy's
signal is days old. The next run of a real-money portfolio (stage
``live_small`` or ``live_scale``) still sends its closes, but every new
entry waits until the owner has read what changed and confirms.

**Time off** comes from the scheduler's own record
(``scheduler_instances``): a gap between the last heartbeat of the
instances so far and the next one's start. It counts only when a whole
session of the exchange calendar (open to close) lies inside the gap.
Every gap since the portfolio's last hold, or since it moved to real
money, counts, not only the newest: an update often restarts Stonks again
minutes after the PC comes back. A sleep that the same process survives
leaves no new instance and is not seen here (the outside check,
REQ-OPS-HLT-10, is what notices a sleeping PC).

**The hold** is one ``downtime_holds`` row per portfolio and time off
(state migration 153), with what changed meanwhile: fills booked since
the PC went off (stop fills among them) and protective stops that ended.
Whatever wants to open a position first opens the hold
(:func:`real_money_hold`): the ``downtime_hold`` trade gate of the daily
run, a manual order, the intraday engine and live options. The owner
confirms it once (:func:`confirm_hold`), which is audited. This module is
the only writer of the table.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.notify.events import MAX_NAMED, Audience, Event, name_some
from stonks.production.live.stages import (
    get_stage,
    real_money_start,
    stages_enabled,
    trades_real_money,
)
from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState

__all__ = [
    "CONFIRMED_ACTION",
    "DEFAULT_CALENDAR",
    "DowntimeError",
    "DowntimeHold",
    "TimeOff",
    "changes_while_off",
    "confirm_hold",
    "describe_changes",
    "hold_in_force",
    "hold_reason",
    "holds",
    "last_time_off",
    "open_hold",
    "real_money_hold",
    "recorded",
]

_log = get_logger("stonks.production.live.downtime")

TABLE = "downtime_holds"
#: The audit action of an owner's confirmation.
CONFIRMED_ACTION = "live.downtime_confirmed"
#: The calendar whose sessions count (the submit window's, by default).
DEFAULT_CALENDAR = "XNYS"
#: Protective stop states that mean the stop no longer protects anything.
_ENDED = ("cancelled", "expired", "rejected")

#: No exchange session is shorter, so a shorter gap needs no calendar.
_SHORTEST_SESSION = timedelta(hours=1)

Publish = Callable[[Event], object]


class DowntimeError(ValueError):
    """A confirmation that cannot happen (no such hold, confirmed already)."""


@dataclass(frozen=True)
class TimeOff:
    off_from: datetime
    off_until: datetime
    #: The sessions missed whole, oldest first.
    sessions: tuple[date, ...]


@dataclass(frozen=True)
class DowntimeHold:
    id: int
    portfolio_id: str
    off_from: datetime
    off_until: datetime
    sessions: int
    changes: tuple[dict[str, Any], ...]
    opened_at: datetime
    confirmed_at: datetime | None = None
    confirmed_by: str | None = None

    @property
    def in_force(self) -> bool:
        return self.confirmed_at is None

    @classmethod
    def from_row(cls, row: Any) -> DowntimeHold:
        try:
            changes = json.loads(row["changes_json"] or "[]")
        except ValueError:
            changes = []
        return cls(
            id=int(row["id"]),
            portfolio_id=str(row["portfolio_id"]),
            off_from=_parse(row["off_from"]),
            off_until=_parse(row["off_until"]),
            sessions=int(row["sessions"]),
            changes=tuple(c for c in changes if isinstance(c, dict)),
            opened_at=_parse(row["opened_at"]),
            confirmed_at=_parse(row["confirmed_at"]) if row["confirmed_at"] else None,
            confirmed_by=row["confirmed_by"],
        )


def _parse(value: str) -> datetime:
    when = datetime.fromisoformat(str(value))
    return when if when.tzinfo is not None else when.replace(tzinfo=UTC)


def _table(state: SqliteState, name: str) -> bool:
    rows = state.sql("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", [name])
    return bool(rows)


def recorded(state: SqliteState) -> bool:
    """The state DB carries the table (migration 153)."""
    return _table(state, TABLE)


# ---- time off -------------------------------------------------------------------------


def last_time_off(
    state: SqliteState, *, after: datetime | None = None, calendar: str = DEFAULT_CALENDAR
) -> TimeOff | None:
    """The time off that ended after ``after``: every gap between scheduler
    instances with at least one full session of ``calendar`` inside it, from
    the start of the first to the end of the last. ``None`` without one."""
    from stonks.scheduling.calendar import get_calendar

    if not _table(state, "scheduler_instances"):
        return None
    rows = state.sql("SELECT started_at, heartbeat_at FROM scheduler_instances")
    if len(rows) < 2:
        return None
    lives = sorted((_parse(r["started_at"]), _parse(r["heartbeat_at"])) for r in rows)
    found: list[TimeOff] = []
    alive_until = lives[0][1]
    for started, beat in lives[1:]:
        if started - alive_until >= _SHORTEST_SESSION and (after is None or started > after):
            sessions = tuple(
                s.date
                for s in get_calendar(calendar).sessions(alive_until.date(), started.date())
                if s.open >= alive_until and s.close <= started
            )
            if sessions:
                found.append(TimeOff(off_from=alive_until, off_until=started, sessions=sessions))
        alive_until = max(alive_until, beat)
    if not found:
        return None
    return TimeOff(
        off_from=found[0].off_from,
        off_until=found[-1].off_until,
        sessions=tuple(day for off in found for day in off.sessions),
    )


def changes_while_off(
    state: SqliteState, portfolio_id: str, since: datetime
) -> list[dict[str, Any]]:
    """What changed in the book since ``since``: every fill booked (stop
    fills marked ``protective``) and every protective stop that ended at
    the broker, oldest first."""
    stamp = since.astimezone(UTC).isoformat()
    out: list[dict[str, Any]] = []
    fills = state.sql(
        f"SELECT f.ticker, o.side, {AS_TRADED}, f.filled_at,"
        " COALESCE(o.protective, 0) AS protective"
        " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        " WHERE f.portfolio_id = ? AND f.filled_at > ? ORDER BY f.filled_at, f.id",
        [portfolio_id, stamp],
    )
    for r in fills:
        out.append(
            {
                "kind": "fill",
                "ticker": r["ticker"],
                "side": r["side"],
                "quantity": float(r["quantity"]),
                "price": float(r["price"]),
                "protective": bool(r["protective"]),
                "at": r["filled_at"],
            }
        )
    ended = state.sql(
        "SELECT ticker, side, quantity, COALESCE(state, status) AS state, updated_at"
        " FROM orders WHERE portfolio_id = ? AND protective = 1 AND updated_at > ?"
        f" AND COALESCE(state, status) IN ({', '.join('?' for _ in _ENDED)})"
        " ORDER BY updated_at",
        [portfolio_id, stamp, *_ENDED],
    )
    for r in ended:
        out.append(
            {
                "kind": "stop_ended",
                "ticker": r["ticker"],
                "side": r["side"],
                "quantity": float(r["quantity"]),
                "state": r["state"],
                "at": r["updated_at"],
            }
        )
    out.sort(key=lambda c: str(c["at"]))
    return out


# ---- holds ----------------------------------------------------------------------------


def holds(state: SqliteState, portfolio_id: str, *, limit: int = 20) -> list[DowntimeHold]:
    """The portfolio's holds, newest first."""
    if not recorded(state):
        return []
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? ORDER BY off_until DESC, id DESC LIMIT ?",
        [portfolio_id, limit],
    )
    return [DowntimeHold.from_row(r) for r in rows]


def hold_in_force(state: SqliteState, portfolio_id: str) -> DowntimeHold | None:
    """The oldest hold the owner has not confirmed yet, or ``None``."""
    if not recorded(state):
        return None
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE portfolio_id = ? AND confirmed_at IS NULL"
        " ORDER BY off_until, id LIMIT 1",
        [portfolio_id],
    )
    return DowntimeHold.from_row(rows[0]) if rows else None


def _settled_until(state: SqliteState, portfolio_id: str) -> datetime | None:
    """Time off that ended by then needs no hold: a hold the owner confirmed
    covers it, or the portfolio traded no real money yet."""
    known = [h.off_until for h in holds(state, portfolio_id, limit=1)]
    start = real_money_start(state, portfolio_id)
    if start is not None:
        known.append(start)
    return max(known, default=None)


def open_hold(
    state: SqliteState,
    portfolio_id: str,
    *,
    calendar: str = DEFAULT_CALENDAR,
    dry_run: bool = False,
    clock: Clock = SYSTEM_CLOCK,
) -> tuple[DowntimeHold | None, bool]:
    """The hold in force for the portfolio, opening one for the time off
    since its last hold (or since it moved to real money) when it has none.
    Returns ``(hold, created)``. A dry run builds the hold without writing
    it (``id`` 0)."""
    if not recorded(state):
        return None, False
    current = hold_in_force(state, portfolio_id)
    if current is not None:
        return current, False
    off = last_time_off(state, after=_settled_until(state, portfolio_id), calendar=calendar)
    if off is None:
        return None, False
    changes = changes_while_off(state, portfolio_id, off.off_from)
    now = clock.now().astimezone(UTC)
    if dry_run:
        hold = DowntimeHold(
            id=0,
            portfolio_id=portfolio_id,
            off_from=off.off_from,
            off_until=off.off_until,
            sessions=len(off.sessions),
            changes=tuple(changes),
            opened_at=now,
        )
        return hold, False
    cur = state.execute(
        f"INSERT INTO {TABLE} (portfolio_id, off_from, off_until, sessions, changes_json,"
        " opened_at) VALUES (?, ?, ?, ?, ?, ?)",
        [
            portfolio_id,
            off.off_from.astimezone(UTC).isoformat(),
            off.off_until.astimezone(UTC).isoformat(),
            len(off.sessions),
            json.dumps(changes, default=str),
            now.isoformat(),
        ],
    )
    hold_id = int(cur.lastrowid or 0)
    _log.warning(
        "downtime.hold_opened",
        portfolio_id=portfolio_id,
        hold_id=hold_id,
        sessions=len(off.sessions),
        changes=len(changes),
    )
    rows = state.sql(f"SELECT * FROM {TABLE} WHERE id = ?", [hold_id])
    return DowntimeHold.from_row(rows[0]), True


def real_money_hold(
    state: SqliteState,
    portfolio_id: str,
    *,
    dry_run: bool = False,
    publish: Publish | None = None,
) -> DowntimeHold | None:
    """The hold that keeps new entries of a real-money portfolio waiting, or
    ``None``. Opens it when time off calls for one and tells the owner once.
    A dry run holds the same way and writes and sends nothing."""
    if not stages_enabled(state) or not trades_real_money(get_stage(state, portfolio_id)):
        return None
    hold, created = open_hold(state, portfolio_id, dry_run=dry_run)
    if hold is not None and created:
        _notify(state, hold, publish)
    return hold


def hold_reason(hold: DowntimeHold) -> str:
    """Why new entries wait, for a run summary or a refused order."""
    days = "a full session" if hold.sessions == 1 else f"{hold.sessions} full sessions"
    return (
        f"Stonks was off for {days}: closes go out, new entries wait until the owner"
        " confirms what changed meanwhile on the Portfolios page"
    )


def _notify(state: SqliteState, hold: DowntimeHold, publish: Publish | None) -> None:
    days = "a full session" if hold.sessions == 1 else f"{hold.sessions} full sessions"
    event = Event(
        category="risk",
        level="warning",
        urgency="high",
        title="Stonks was off: new buys wait for you",
        body=(
            f"Stonks was off for {days}. Sales still go out. New buys wait until you"
            f" confirm on the Portfolios page. {describe_changes(hold.changes)}"
        ),
        audience=Audience.owner_of(hold.portfolio_id),
        dedupe_key=f"downtime:{hold.id}",
        deep_link="/portfolios",
        portfolio_id=hold.portfolio_id,
    )
    try:
        if publish is None:
            from stonks.notify.router import configured_router

            publish = configured_router(state).publish
        publish(event)
    except Exception as exc:  # the hold is in force already
        _log.error("downtime.notify_failed", hold_id=hold.id, error=str(exc))


def confirm_hold(
    state: SqliteState,
    portfolio_id: str,
    hold_id: int,
    *,
    actor: str,
    clock: Clock = SYSTEM_CLOCK,
) -> DowntimeHold:
    """The owner read what changed: new entries may go out again."""
    if not recorded(state):
        raise DowntimeError("no downtime holds here: run `stonks db init`")
    rows = state.sql(
        f"SELECT * FROM {TABLE} WHERE id = ? AND portfolio_id = ?", [hold_id, portfolio_id]
    )
    if not rows:
        raise DowntimeError(f"no such hold for {portfolio_id}: {hold_id}")
    if rows[0]["confirmed_at"]:
        raise DowntimeError("this hold was confirmed already")
    now = clock.now().astimezone(UTC).isoformat()
    with state.transaction():
        state.execute(
            f"UPDATE {TABLE} SET confirmed_at = ?, confirmed_by = ? WHERE id = ?",
            [now, actor, hold_id],
        )
        AuditLog(state).record(
            actor,
            CONFIRMED_ACTION,
            "portfolio",
            portfolio_id,
            portfolio_id=portfolio_id,
            details={"hold_id": hold_id, "sessions": int(rows[0]["sessions"])},
        )
    _log.info("downtime.hold_confirmed", portfolio_id=portfolio_id, hold_id=hold_id, actor=actor)
    return DowntimeHold.from_row(state.sql(f"SELECT * FROM {TABLE} WHERE id = ?", [hold_id])[0])


def describe_changes(changes: Sequence[dict[str, Any]], *, limit: int = MAX_NAMED) -> str:
    """The changes in plain words for a notice: at most ``limit`` tickers and
    never a size or a price, since push services see it (REQ-NOTIF-TRADE-7).
    The Portfolios page shows the rest."""
    if not changes:
        return "Nothing was bought or sold meanwhile."
    names = list(dict.fromkeys(str(c.get("ticker")) for c in changes))
    shown = set(names[:limit])
    groups: dict[str, list[str]] = {}
    for c in changes:
        ticker = str(c.get("ticker"))
        if ticker not in shown:
            continue
        if c.get("kind") == "fill":
            what = "Sold" if c.get("side") == "sell" else "Bought"
            if c.get("protective"):
                what += " by its stop"
        else:
            what = "Stop ended"
        groups.setdefault(what, []).append(ticker)
    lines = [f"{what}: {name_some(tickers, limit)}." for what, tickers in groups.items()]
    if len(names) > limit:
        lines.append(f"And {len(names) - limit} more.")
    return " ".join(lines)
