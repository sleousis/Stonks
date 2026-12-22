"""A viewer asks the admins for trader access (REQ-UX-ROLE-10).

One request per person waits at a time. A person may ask once a week,
whatever became of the last request. An admin answers it in one of two ways:

- they make the person a trader. The role change itself settles the request
  (:func:`settle_granted`, called by the one place that changes a role), so
  a change on the People page, the person's page or the shell all count;
- they decline it with a reason the person reads in their profile.

This asks for a role, never for real money: that stays each trader's own
step (:mod:`stonks.accounts.real_money`, Owner S10).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from sqlite3 import Row
from typing import Literal, get_args

from stonks.accounts.audit import AuditLog
from stonks.accounts.models import Role
from stonks.app.errors import ConflictError, NotFoundError, RateLimitedError
from stonks.store.state import SqliteState

__all__ = [
    "ASK_AGAIN",
    "AccessRequest",
    "AccessRequests",
    "RequestStatus",
    "WaitingRequest",
    "settle_granted",
]

RequestStatus = Literal["sent", "granted", "declined"]
REQUEST_STATUSES: tuple[str, ...] = get_args(RequestStatus)

#: A person may ask this often.
ASK_AGAIN = timedelta(days=7)

Clock = Callable[[], datetime]


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


@dataclass(frozen=True)
class AccessRequest:
    id: int
    user_id: str
    status: RequestStatus
    sent_at: datetime
    decided_at: datetime | None
    #: Why it was declined.
    reason: str | None

    @classmethod
    def from_row(cls, row: Row) -> AccessRequest:
        decided = row["decided_at"]
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            status=row["status"],
            sent_at=datetime.fromisoformat(row["sent_at"]),
            decided_at=datetime.fromisoformat(decided) if decided else None,
            reason=row["reason"],
        )

    @property
    def next_at(self) -> datetime:
        """From when the person may ask again."""
        return self.sent_at + ASK_AGAIN


@dataclass(frozen=True)
class WaitingRequest:
    """A request an admin has not answered, with who sent it."""

    id: int
    user_id: str
    display_name: str
    sent_at: datetime


class AccessRequests:
    def __init__(self, state: SqliteState, *, clock: Clock | None = None) -> None:
        self._state = state
        self._now = clock or (lambda: datetime.now(UTC))

    def latest(self, user_id: str) -> AccessRequest | None:
        rows = self._state.sql(
            "SELECT * FROM access_requests WHERE user_id = ? ORDER BY id DESC LIMIT 1", [user_id]
        )
        return AccessRequest.from_row(rows[0]) if rows else None

    def waiting(self) -> list[WaitingRequest]:
        """The requests to answer, the oldest first. A person who was
        disabled or deleted since is left out."""
        rows = self._state.sql(
            "SELECT r.id, r.user_id, r.sent_at, u.display_name FROM access_requests r"
            " JOIN users u ON u.id = r.user_id"
            " WHERE r.status = 'sent' AND u.role = ? AND u.status = 'active'"
            " AND u.deleted_at IS NULL ORDER BY r.sent_at, r.id",
            [Role.VIEWER.value],
        )
        return [
            WaitingRequest(
                id=r["id"],
                user_id=r["user_id"],
                display_name=r["display_name"],
                sent_at=datetime.fromisoformat(r["sent_at"]),
            )
            for r in rows
        ]

    def send(self, user_id: str, *, actor: str, ip: str | None = None) -> AccessRequest:
        """Ask. 409 for someone who already trades, 429 within a week of
        the last request."""
        with self._state.transaction():
            rows = self._state.sql("SELECT role FROM users WHERE id = ?", [user_id])
            if not rows:
                raise NotFoundError("this account no longer exists")
            if rows[0]["role"] != Role.VIEWER.value:
                raise ConflictError("your account can trade already")
            now = self._now()
            last = self.latest(user_id)
            if last is not None and now < last.next_at:
                wait = int((last.next_at - now).total_seconds())
                raise RateLimitedError(
                    "you can ask for trader access once a week", retry_after=max(1, wait)
                )
            if last is not None and last.status == "sent":
                self._state.execute(
                    "UPDATE access_requests SET sent_at = ? WHERE id = ?", [_iso(now), last.id]
                )
            else:
                self._state.execute(
                    "INSERT INTO access_requests (user_id, sent_at) VALUES (?, ?)",
                    [user_id, _iso(now)],
                )
            AuditLog(self._state).record(actor, "access_request.sent", "user", user_id, ip=ip)
            sent = self.latest(user_id)
            assert sent is not None
            return sent

    def decline(
        self, request_id: int, *, actor: str, reason: str, ip: str | None = None
    ) -> AccessRequest:
        """Say no, with a reason the person reads. 409 once it is answered."""
        reason = reason.strip()
        with self._state.transaction():
            rows = self._state.sql("SELECT * FROM access_requests WHERE id = ?", [request_id])
            if not rows:
                raise NotFoundError("this request no longer exists")
            if rows[0]["status"] != "sent":
                raise ConflictError("this request was answered already")
            self._state.execute(
                "UPDATE access_requests SET status = 'declined', decided_at = ?, decided_by = ?,"
                " reason = ? WHERE id = ?",
                [_iso(self._now()), actor, reason, request_id],
            )
            AuditLog(self._state).record(
                actor,
                "access_request.declined",
                "user",
                rows[0]["user_id"],
                details={"reason": reason},
                ip=ip,
            )
            done = self._state.sql("SELECT * FROM access_requests WHERE id = ?", [request_id])
            return AccessRequest.from_row(done[0])


def settle_granted(state: SqliteState, user_id: str, *, actor: str, now: datetime) -> None:
    """The person may trade now, so the request that waited is granted. Runs
    inside the role change, whose audit row and notice already say it."""
    state.execute(
        "UPDATE access_requests SET status = 'granted', decided_at = ?, decided_by = ?"
        " WHERE user_id = ? AND status = 'sent'",
        [_iso(now), actor, user_id],
    )
