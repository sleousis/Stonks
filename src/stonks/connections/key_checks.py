"""What each connection's key may do, as last read (REQ-LEAD-COIN-8, -9).

Every reading is a row of ``connection_key_checks``. A key that can move
money out stops every new order from Stonks until a later reading says it
no longer can. Only the newest answer counts: a reading with no answer
never clears a stop, and never proves a key safe.

An exchange that documents no way to ask needs the trader's written word
instead (:func:`confirm_withdrawal_off`).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from stonks.accounts.audit import AuditLog
from stonks.accounts.scope import Scope
from stonks.connections.base import ConnectionsError, KeyOutcome, KeyReading, KeyRefused
from stonks.store.state import SqliteState

#: What a trader types to confirm that withdrawal is off.
WITHDRAWAL_OFF = "WITHDRAWAL IS OFF"


@dataclass(frozen=True)
class KeyCheck:
    outcome: KeyOutcome
    checked_at: datetime
    permissions: tuple[str, ...] = ()
    remove: tuple[str, ...] = ()


@dataclass(frozen=True)
class OrderStop:
    """Why orders are held. ``sells`` too when ``every_order`` is on."""

    reason: str
    every_order: bool


def record_reading(
    state: SqliteState, connection_id: str, reading: KeyReading, now: datetime
) -> None:
    state.execute(
        "INSERT INTO connection_key_checks (connection_id, checked_at, outcome,"
        " permissions_json, remove_json) VALUES (?, ?, ?, ?, ?)",
        [connection_id, _iso(now), reading.outcome, json.dumps(list(reading.permissions)),
         json.dumps(list(reading.remove))],
    )  # fmt: skip


def last_check(
    state: SqliteState, connection_id: str, *, answered: bool = False
) -> KeyCheck | None:
    """The newest reading. With ``answered`` the newest one that says what
    the key may do."""
    rows = state.sql(
        "SELECT * FROM connection_key_checks WHERE connection_id = ?"
        + (" AND outcome <> 'unanswered'" if answered else "")
        + " ORDER BY id DESC LIMIT 1",
        [connection_id],
    )
    if not rows:
        return None
    row = rows[0]
    return KeyCheck(
        outcome=cast("KeyOutcome", row["outcome"]),
        checked_at=datetime.fromisoformat(row["checked_at"]),
        permissions=tuple(json.loads(row["permissions_json"])),
        remove=tuple(json.loads(row["remove_json"])),
    )


def confirm_withdrawal_off(
    state: SqliteState, scope: Scope, connection_id: str, statement: str, now: datetime
) -> None:
    """Keep the trader's written word that withdrawal is off for this key.
    The caller has checked that the connection is theirs."""
    if scope.is_service:
        raise ConnectionsError("only the person who made the key can confirm this")
    if " ".join(statement.split()).upper() != WITHDRAWAL_OFF:
        raise ConnectionsError(f"type {WITHDRAWAL_OFF} to confirm")
    with state.transaction():
        state.execute(
            "INSERT INTO withdrawal_confirmations (connection_id, user_id, statement,"
            " confirmed_at) VALUES (?, ?, ?, ?)",
            [connection_id, scope.user_id, WITHDRAWAL_OFF, _iso(now)],
        )
        AuditLog(state).record(
            scope.actor,
            "connection.withdrawal_off_confirmed",
            "broker_connection",
            connection_id,
            details={"statement": WITHDRAWAL_OFF},
        )


def confirmed_at(state: SqliteState, connection_id: str) -> datetime | None:
    rows = state.sql(
        "SELECT confirmed_at FROM withdrawal_confirmations WHERE connection_id = ?"
        " ORDER BY id DESC LIMIT 1",
        [connection_id],
    )
    return datetime.fromisoformat(rows[0]["confirmed_at"]) if rows else None


def order_stop(
    state: SqliteState, connection_id: str, name: str, now: datetime, max_age: timedelta
) -> OrderStop | None:
    """Why ``name``'s orders are held for this connection's key, or
    ``None``. A key with the right to withdraw holds every new order. A key
    nobody could check for longer than ``max_age`` holds buys only, so a
    holding can still be sold (P28)."""
    check = last_check(state, connection_id, answered=True)
    if check is not None and check.outcome == "withdraw":
        return OrderStop(withdraw_text(name, check.remove), every_order=True)
    if check is not None and check.outcome == "undocumented":
        if confirmed_at(state, connection_id) is None:
            return OrderStop(
                f"confirm in writing that withdrawal is off for your {name} key before the"
                " first order (Broker connections)",
                every_order=True,
            )
        return None
    if check is None or now - check.checked_at > max_age:
        return OrderStop(
            f"{name} has not said for a day what your key may do, so Stonks sends no new buys"
            " there. Sells still go out",
            every_order=False,
        )
    return None


def withdraw_text(name: str, remove: tuple[str, ...]) -> str:
    what = ", ".join(remove) or "withdrawal"
    return (
        f"your {name} key can move money out, so Stonks sends no new orders with it. Remove"
        f" this from the key: {what}. Then check the key again (Broker connections)"
    )


def refuse_unsafe(reading: KeyReading, name: str, link: str | None) -> None:
    """Raise :class:`KeyRefused` for a key that may not be connected."""
    where = f" at {link}" if link else ""
    if reading.outcome == "withdraw":
        what = ", ".join(reading.remove) or "withdrawal"
        raise KeyRefused(
            f"this {name} key can move money out, so Stonks does not take it. Remove this"
            f" permission{where} and paste the key again: {what}. Nothing was stored."
        )
    if reading.outcome == "unanswered":
        raise KeyRefused(
            f"{name} did not say what this key may do, so Stonks does not take it. Try again"
            f" in a few minutes, and check{where} that withdrawal is off. Nothing was stored."
        )


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


__all__: list[Any] = [
    "WITHDRAWAL_OFF",
    "KeyCheck",
    "OrderStop",
    "confirm_withdrawal_off",
    "confirmed_at",
    "last_check",
    "order_stop",
    "record_reading",
    "refuse_unsafe",
    "withdraw_text",
]
