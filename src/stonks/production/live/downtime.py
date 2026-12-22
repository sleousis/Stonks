"""Time off: hold a real-money book's new entries until its owner confirms
(REQ-EXEC-DOWN-6).

When Stonks was off for at least one full trading session, the world
moved on without it: stops may have filled, prices gapped, a strategy's
signal is days old. The next run of a real-money portfolio (stage
``live_small`` or ``live_scale``) still sends its closes, but every new
entry waits until the owner has read what changed and confirms.

**Time off** comes from the scheduler's own record
(``scheduler_instances``): the gap between the last heartbeat of the
instances before the newest one and the newest one's start. It counts
only when a whole session of the exchange calendar (open to close) lies
inside the gap. A sleep that the same process survives leaves no new
instance and is not seen here (the outside check, REQ-OPS-HLT-10, is what
notices a sleeping PC).

**The hold** is one ``downtime_holds`` row per portfolio and time off
(state migration 126), written by the ``downtime_hold`` trade gate on the
first run after the restart, with what changed meanwhile: fills booked
since the PC went off (stop fills among them) and protective stops that
ended. The owner confirms it once (:func:`confirm_hold`), which is
audited. This module is the only writer of the table.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import Any

from stonks.accounts.audit import AuditLog
from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.logging import get_logger
from stonks.store.state import SqliteState

__all__ = [
    "CONFIRMED_ACTION",
    "DEFAULT_CALENDAR",
    "DowntimeError",
    "DowntimeHold",
    "TimeOff",
    "changes_while_off",
    "confirm_hold",
    "hold_in_force",
    "holds",
    "last_time_off",
    "open_hold",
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
    """The state DB carries the table (migration 126)."""
    return _table(state, TABLE)


# ---- time off -------------------------------------------------------------------------


def last_time_off(state: SqliteState, *, calendar: str = DEFAULT_CALENDAR) -> TimeOff | None:
    """The gap before the newest scheduler instance, when at least one full
    session of ``calendar`` lies inside it, else ``None``."""
    from stonks.scheduling.calendar import get_calendar

    if not _table(state, "scheduler_instances"):
        return None
    rows = state.sql("SELECT started_at, heartbeat_at FROM scheduler_instances")
    if len(rows) < 2:
        return None
    starts = sorted((_parse(r["started_at"]), _parse(r["heartbeat_at"])) for r in rows)
    off_until = starts[-1][0]
    before = [beat for started, beat in starts if started < off_until]
    if not before:
        return None
    off_from = max(before)
    if off_from >= off_until:
        return None
    sessions = tuple(
        s.date
        for s in get_calendar(calendar).sessions(off_from.date(), off_until.date())
        if s.open >= off_from and s.close <= off_until
    )
    if not sessions:
        return None
    return TimeOff(off_from=off_from, off_until=off_until, sessions=sessions)


def changes_while_off(
    state: SqliteState, portfolio_id: str, since: datetime
) -> list[dict[str, Any]]:
    """What changed in the book since ``since``: every fill booked (stop
    fills marked ``protective``) and every protective stop that ended at
    the broker, oldest first."""
    stamp = since.astimezone(UTC).isoformat()
    out: list[dict[str, Any]] = []
    fills = state.sql(
        "SELECT f.ticker, o.side, f.quantity, f.price, f.filled_at,"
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


def open_hold(
    state: SqliteState,
    portfolio_id: str,
    *,
    calendar: str = DEFAULT_CALENDAR,
    dry_run: bool = False,
    clock: Clock = SYSTEM_CLOCK,
) -> tuple[DowntimeHold | None, bool]:
    """The hold in force for the portfolio, opening one for the latest time
    off when it has none yet. Returns ``(hold, created)``. A dry run builds
    the hold without writing it (``id`` 0)."""
    if not recorded(state):
        return None, False
    current = hold_in_force(state, portfolio_id)
    if current is not None:
        return current, False
    off = last_time_off(state, calendar=calendar)
    if off is None:
        return None, False
    seen = state.sql(
        f"SELECT 1 FROM {TABLE} WHERE portfolio_id = ? AND off_until = ?",
        [portfolio_id, off.off_until.astimezone(UTC).isoformat()],
    )
    if seen:  # confirmed already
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


def describe_changes(changes: Sequence[dict[str, Any]], *, limit: int = 8) -> str:
    """The changes in plain words for a notice."""
    if not changes:
        return "Nothing was bought or sold meanwhile."
    lines: list[str] = []
    for c in changes[:limit]:
        qty = f"{float(c.get('quantity') or 0):g}"
        if c.get("kind") == "fill":
            verb = "Sold" if c.get("side") == "sell" else "Bought"
            how = " by its stop" if c.get("protective") else ""
            lines.append(f"{verb} {qty} {c.get('ticker')} at {float(c.get('price') or 0):g}{how}.")
        else:
            lines.append(f"The stop on {c.get('ticker')} ended ({c.get('state')}).")
    if len(changes) > limit:
        lines.append(f"And {len(changes) - limit} more.")
    return " ".join(lines)
