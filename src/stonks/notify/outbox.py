"""Queue one message for one person with no new feed row, and drop what
waits for a person.

The router writes a feed row for every event. A daily summary and a resend
are about rows the feed already has, so they go straight into the outbox.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from stonks.notify.amounts import hide_for_category
from stonks.notify.prefs import PreferenceStore
from stonks.store.state import SqliteState


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def add_deliveries(
    state: SqliteState,
    notification_id: int,
    user_id: str,
    targets: Iterable[tuple[str, str]],
    *,
    now: datetime,
) -> int:
    """One due delivery row per ``(channel, target id)``. Returns how many."""
    count = 0
    for channel, target_id in targets:
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel,"
            " target_id, next_attempt_at, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            [notification_id, user_id, channel, target_id, _iso(now), _iso(now), _iso(now)],
        )
        count += 1
    return count


def enqueue(
    state: SqliteState,
    *,
    user_id: str,
    category: str,
    title: str,
    body: str,
    targets: Iterable[tuple[str, str]],
    now: datetime,
    level: str = "info",
    urgency: str = "normal",
    deep_link: str | None = None,
    strategy_id: str | None = None,
    portfolio_id: str | None = None,
    alert_id: int | None = None,
) -> int:
    """One outbox row and its deliveries, in the caller's transaction.
    ``title`` and ``body`` must be clean and redacted already. They are
    masked again here: the person may have hidden amounts since the text was
    first made (REQ-BOOKS-INT-5). Returns how many deliveries were queued."""
    if PreferenceStore(state).settings(user_id).hide_amounts:
        title, body = hide_for_category(title, category), hide_for_category(body, category)
    nid = state.execute(
        "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
        " deep_link, strategy_id, portfolio_id, alert_id, created_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            user_id,
            category,
            level,
            urgency,
            title,
            body,
            deep_link,
            strategy_id,
            portfolio_id,
            alert_id,
            _iso(now),
        ],
    ).lastrowid
    assert nid is not None
    return add_deliveries(state, nid, user_id, targets, now=now)


def cancel_queued(state: SqliteState, user_id: str, *, reason: str, now: datetime) -> int:
    """Cancel every delivery still queued for ``user_id`` and empty their
    daily summary, in the caller's transaction. Called when an account is
    disabled and again when it is enabled, so a person who comes back gets
    no backlog (REQ-NOTIF-ROLE-6). Their feed keeps every row. Returns how
    many deliveries were cancelled."""
    cur = state.execute(
        "UPDATE notification_deliveries SET status = 'cancelled', last_error = ?,"
        " updated_at = ?, claimed_by = NULL"
        " WHERE user_id = ? AND status IN ('pending', 'deferred', 'failed', 'sending')",
        [reason, _iso(now), user_id],
    )
    state.execute("DELETE FROM notification_digest_queue WHERE user_id = ?", [user_id])
    return cur.rowcount or 0
