"""Requests to reset a lost second factor (REQ-ACCT-REG-15).

A self-registered person who lost both the authenticator and the recovery
codes asks from the code screen. The emailed link confirms the request and
writes one row here with ``due_at`` set the wait later (72 hours by
default). Every channel tells the account at once. A signed-in session can
cancel the row in that time. Once due, the next sign-in with the password
clears the second factor (:meth:`AuthService.login`) and the person sets up
a new one.

The storage layer only. :class:`~stonks.signup.service.SignupService`
sends the links and notices.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.store.state import SqliteState


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class RecoveryRequest:
    id: int
    user_id: str
    confirmed_at: str
    due_at: str

    @classmethod
    def from_row(cls, row: Any) -> RecoveryRequest:
        return cls(
            id=int(row["id"]),
            user_id=row["user_id"],
            confirmed_at=row["confirmed_at"],
            due_at=row["due_at"],
        )


class RecoveryRequests:
    def __init__(self, state: SqliteState) -> None:
        self._state = state

    def open(self, user_id: str) -> RecoveryRequest | None:
        """The waiting request of ``user_id`` (not cancelled, not done)."""
        rows = self._state.sql(
            "SELECT * FROM mfa_recovery_requests WHERE user_id = ? AND cancelled_at IS NULL"
            " AND done_at IS NULL ORDER BY id DESC LIMIT 1",
            [user_id],
        )
        return RecoveryRequest.from_row(rows[0]) if rows else None

    def start(self, user_id: str, *, now: datetime, due: datetime) -> RecoveryRequest:
        """A confirmed request. A request that already waits stands as it
        is, so asking twice never moves the date. Call inside a transaction."""
        current = self.open(user_id)
        if current is not None:
            return current
        new_id = self._state.execute(
            "INSERT INTO mfa_recovery_requests (user_id, confirmed_at, due_at) VALUES (?, ?, ?)",
            [user_id, _iso(now), _iso(due)],
        ).lastrowid
        assert new_id is not None
        return RecoveryRequest(int(new_id), user_id, _iso(now), _iso(due))

    def cancel(self, user_id: str, *, actor: str, now: datetime) -> bool:
        cur = self._state.execute(
            "UPDATE mfa_recovery_requests SET cancelled_at = ?, cancelled_by = ?"
            " WHERE user_id = ? AND cancelled_at IS NULL AND done_at IS NULL",
            [_iso(now), actor, user_id],
        )
        return cur.rowcount > 0

    def take_due(self, user_id: str, *, now: datetime) -> RecoveryRequest | None:
        """Mark the due request done and return it, or None when nothing
        is due. Only one caller wins. Call inside a transaction."""
        current = self.open(user_id)
        if current is None or datetime.fromisoformat(current.due_at) > now:
            return None
        claimed = self._state.execute(
            "UPDATE mfa_recovery_requests SET done_at = ? WHERE id = ? AND done_at IS NULL"
            " AND cancelled_at IS NULL",
            [_iso(now), current.id],
        )
        return current if claimed.rowcount == 1 else None
