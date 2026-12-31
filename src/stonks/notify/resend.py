"""Send a dead delivery again (REQ-NOTIF-OPS-7).

A delivery goes dead after its last retry, or when the push service or mail
server refuses it for good. For :data:`RESEND_DAYS` days the person may send
it again from their settings, once a minute like the test notification.

The message is queued as a fresh outbox row for the channel's targets of
today, so a phone that replaced the old one gets it, and its age starts
again. The dead row ends ``skipped`` and leaves the list.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from stonks.accounts import AccountsError, NotFound, Scope
from stonks.core.clock import SYSTEM_CLOCK
from stonks.notify.channels import Channel
from stonks.notify.outbox import enqueue
from stonks.store.state import SqliteState

RESEND_DAYS = 30
RESEND_EVERY = timedelta(minutes=1)

#: What each channel is called in an answer to a person.
_CHANNEL_NAMES = {
    "webpush": "Push",
    "email": "Email",
    "telegram": "Telegram",
    "webhook": "Your webhook",
}


class TooSoon(Exception):
    """A resend in the last minute. ``retry_after``: seconds to wait."""

    def __init__(self, retry_after: int) -> None:
        super().__init__("one resend a minute: try again shortly")
        self.retry_after = retry_after


@dataclass(frozen=True)
class FailedDelivery:
    id: int
    channel: str
    category: str
    title: str
    created_at: str
    failed_at: str


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _user(scope: Scope) -> str:
    if scope.is_service:
        raise AccountsError("service principals have no notifications")
    return scope.user_id


_DEAD = (
    " FROM notification_deliveries d JOIN notification_outbox o ON o.id = d.notification_id"
    " WHERE d.user_id = ? AND d.status = 'dead' AND d.updated_at >= ?"
)


def failed_deliveries(
    state: SqliteState, scope: Scope, *, now: datetime | None = None
) -> list[FailedDelivery]:
    """The caller's dead deliveries of the last 30 days, newest first. The
    channel's error text stays on the server: it is for admins."""
    cutoff = _iso((now or SYSTEM_CLOCK.now()) - timedelta(days=RESEND_DAYS))
    rows = state.sql(
        "SELECT d.id, d.channel, o.category, o.title, o.created_at, d.updated_at AS failed_at"
        + _DEAD
        + " ORDER BY d.updated_at DESC, d.id DESC",
        [_user(scope), cutoff],
    )
    return [FailedDelivery(**dict(r)) for r in rows]


def resend(
    state: SqliteState,
    scope: Scope,
    delivery_id: int,
    channels: Mapping[str, Channel],
    *,
    now: datetime | None = None,
) -> int:
    """Queue the message again on the channel that failed. Returns how many
    deliveries were queued (push has one per device). Raises ``NotFound``
    for a delivery that is not the caller's, not dead or too old,
    :class:`TooSoon` within a minute of the last one, and ``AccountsError``
    when the channel no longer reaches the caller."""
    user_id = _user(scope)
    now = now or SYSTEM_CLOCK.now()
    with state.transaction():
        rows = state.sql(
            "SELECT d.channel, o.category, o.level, o.urgency, o.title, o.body, o.deep_link,"
            " o.strategy_id, o.portfolio_id, o.alert_id" + _DEAD + " AND d.id = ?",
            [user_id, _iso(now - timedelta(days=RESEND_DAYS)), delivery_id],
        )
        if not rows:
            raise NotFound("no such failed notification")
        row = dict(rows[0])
        name = row.pop("channel")
        channel = channels.get(name)
        targets = channel.targets(state, user_id) if channel is not None else []
        if not targets:
            label = _CHANNEL_NAMES.get(name, name)
            raise AccountsError(f"{label} no longer reaches you. Set it up again, then resend")
        _take_turn(state, user_id, now)
        state.execute(
            "UPDATE notification_deliveries SET status = 'skipped', updated_at = ?,"
            " last_error = 'sent again by the person' WHERE id = ?",
            [_iso(now), delivery_id],
        )
        return enqueue(state, user_id=user_id, targets=[(name, t) for t in targets], now=now, **row)


def _take_turn(state: SqliteState, user_id: str, now: datetime) -> None:
    """One resend a minute per person, across processes."""
    taken = state.execute(
        "INSERT INTO notification_resends (user_id, last_at) VALUES (?, ?)"
        " ON CONFLICT(user_id) DO UPDATE SET last_at = excluded.last_at"
        " WHERE notification_resends.last_at <= ?",
        [user_id, _iso(now), _iso(now - RESEND_EVERY)],
    ).rowcount
    if taken:
        return
    last = state.sql("SELECT last_at FROM notification_resends WHERE user_id = ?", [user_id])
    wait = datetime.fromisoformat(last[0]["last_at"]) + RESEND_EVERY - now
    raise TooSoon(max(1, math.ceil(wait.total_seconds())))
