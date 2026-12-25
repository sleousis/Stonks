"""A person's own deliveries of the last 30 days (REQ-NOTIF-DELIV-14).

Every delivery row keeps its channel, its attempts, the last error
(redacted before it was stored), when it went out or ended, and why it did
not go. A person sees their own rows with that status and a plain reason.
The channel's raw error stays on the server, as for failed deliveries
(:mod:`stonks.notify.resend`): it can name hosts and addresses.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.accounts import AccountsError, Scope
from stonks.core.clock import SYSTEM_CLOCK
from stonks.notify.worker import BURST_HELD
from stonks.store.state import SqliteState

HISTORY_DAYS = 30

#: Statuses that end a delivery: the time it ended is ``updated_at``.
_ENDED = frozenset({"sent", "dead", "cancelled", "expired", "skipped"})

#: Why a cancelled row did not go, by the worker's reason.
_CANCELLED = {
    "recipient disabled": "Your account was turned off.",
    "channel turned off": "You turned this channel off for it.",
    "target removed": "The device or chat is no longer linked.",
}


@dataclass(frozen=True)
class Delivery:
    id: int
    channel: str
    category: str
    title: str
    status: str
    attempts: int
    created_at: str
    sent_at: str | None
    #: When it was sent, given up, cancelled or expired. None while queued.
    ended_at: str | None
    #: Why it has not gone, or did not go, in plain words. None once sent.
    reason: str | None


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def reason(status: str, last_error: str | None) -> str | None:
    """A delivery's state in plain words, from its status and the worker's
    own reason. Never the channel's error text."""
    if status == "sent":
        return None
    if status == "pending":
        return "Waiting to go out."
    if status == "sending":
        return "Going out now."
    if status == "deferred":
        if last_error == BURST_HELD:
            return "Held to go out with others: many came in a few minutes."
        return "Held for your quiet hours."
    if status == "failed":
        return "The channel did not take it yet. It tries again."
    if status == "dead":
        return "The channel did not take it after every try."
    if status == "expired":
        return "Too old to send. It is in your feed."
    if status == "cancelled":
        return _CANCELLED.get(last_error or "", "Not sent.")
    if last_error == "sent again by the person":
        return "You sent it again."
    return "Not sent."


def deliveries(state: SqliteState, scope: Scope, *, now: datetime | None = None) -> list[Delivery]:
    """The caller's deliveries of the last :data:`HISTORY_DAYS` days, newest
    first."""
    if scope.is_service:
        raise AccountsError("service principals have no notifications")
    cutoff = _iso((now or SYSTEM_CLOCK.now()) - timedelta(days=HISTORY_DAYS))
    rows = state.sql(
        "SELECT d.id, d.channel, o.category, o.title, d.status, d.attempts, d.created_at,"
        " d.sent_at, d.updated_at, d.last_error"
        " FROM notification_deliveries d JOIN notification_outbox o ON o.id = d.notification_id"
        " WHERE d.user_id = ? AND d.created_at >= ? ORDER BY d.id DESC",
        [scope.user_id, cutoff],
    )
    return [
        Delivery(
            id=int(r["id"]),
            channel=str(r["channel"]),
            category=str(r["category"]),
            title=str(r["title"]),
            status=str(r["status"]),
            attempts=int(r["attempts"]),
            created_at=str(r["created_at"]),
            sent_at=r["sent_at"],
            ended_at=r["updated_at"] if r["status"] in _ENDED else None,
            reason=reason(str(r["status"]), r["last_error"]),
        )
        for r in rows
    ]
