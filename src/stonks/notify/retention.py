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
from stonks.retention.state_rows import delete_in_batches
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.retention")

#: Notifications removed per write.
BATCH_ROWS = 500


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def prune_notifications(
    state: SqliteState, settings: OutboxSettings, *, now: datetime
) -> dict[str, int]:
    """One pass. Returns how many outbox, delivery and feed rows went. Each
    :data:`BATCH_ROWS` rows are a write of their own, so a pass over a long
    backlog never keeps the tick or an order waiting."""
    cutoff = _iso(now - timedelta(days=settings.retention_days))
    dead_cutoff = _iso(now - timedelta(days=settings.dead_keep_days))
    sent = delete_in_batches(
        state,
        "notification_outbox",
        "created_at < ? AND NOT EXISTS (SELECT 1 FROM notification_deliveries d"
        " WHERE d.notification_id = notification_outbox.id AND d.status = 'dead'"
        " AND d.updated_at >= ?)",
        [cutoff, dead_cutoff],
        dependents={"notification_deliveries": "notification_id"},
        batch=BATCH_ROWS,
    )
    feed = delete_in_batches(
        state,
        "alerts",
        "user_id IS NOT NULL AND created_at < ?"
        " AND NOT EXISTS (SELECT 1 FROM notification_outbox o WHERE o.alert_id = alerts.id)",
        [cutoff],
        batch=BATCH_ROWS,
    )
    out = {
        "outbox": sent["notification_outbox"],
        "deliveries": sent["notification_deliveries"],
        "feed": feed["alerts"],
    }
    _log.info("notify.retention", **out)
    return out
