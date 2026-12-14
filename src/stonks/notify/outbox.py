"""Queue one message for one person with no new feed row.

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
