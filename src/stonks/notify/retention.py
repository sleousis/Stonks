"""Notification retention (owner decision NOTIF2, REQ-NOTIF-DELIV-9).

Outbox, delivery and feed rows older than ``retention_days`` (180 by
default, ``STONKS_NOTIFY_RETENTION_DAYS``) are deleted by the daily
``account_cleanup`` job. A notification with a delivery that went dead in
the last ``dead_keep_days`` (30) stays, so a failed send can still be
looked into. Rows a person cleared from their feed are pruned the same way.

Pruning a notification also drops its dedupe key, so a key older than the
retention window could fire again; no producer reuses a key that old.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.logging import get_logger
from stonks.notify.settings import OutboxSettings
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.retention")


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def prune_notifications(
    state: SqliteState, settings: OutboxSettings, *, now: datetime
) -> dict[str, int]:
    """One pass. Returns how many outbox, delivery and feed rows went."""
    cutoff = _iso(now - timedelta(days=settings.retention_days))
    dead_cutoff = _iso(now - timedelta(days=settings.dead_keep_days))
    old = (
        "SELECT o.id FROM notification_outbox o WHERE o.created_at < ?"
        " AND NOT EXISTS (SELECT 1 FROM notification_deliveries d"
        " WHERE d.notification_id = o.id AND d.status = 'dead' AND d.updated_at >= ?)"
    )
    with state.transaction():
        deliveries = state.execute(
            f"DELETE FROM notification_deliveries WHERE notification_id IN ({old})",
            [cutoff, dead_cutoff],
        ).rowcount
        outbox = state.execute(
            f"DELETE FROM notification_outbox WHERE id IN ({old})", [cutoff, dead_cutoff]
        ).rowcount
        feed = state.execute(
            "DELETE FROM alerts WHERE user_id IS NOT NULL AND created_at < ?"
            " AND NOT EXISTS (SELECT 1 FROM notification_outbox o WHERE o.alert_id = alerts.id)",
            [cutoff],
        ).rowcount
    out = {
        "outbox": int(outbox or 0),
        "deliveries": int(deliveries or 0),
        "feed": int(feed or 0),
    }
    _log.info("notify.retention", **out)
    return out
