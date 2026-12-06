"""Small helpers the probes share."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.app.status_board.models import ComponentState

#: The newest deliveries of a channel a probe looks at (by id, so the read
#: never scans the table).
DELIVERY_ROWS = 500


def parse_time(value: Any) -> datetime | None:
    """An ISO text or a datetime as an aware UTC datetime (naive is UTC)."""
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        moment = value
    else:
        try:
            moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            return None
    return moment if moment.tzinfo is not None else moment.replace(tzinfo=UTC)


def weekday_seconds(start: datetime, end: datetime) -> float:
    """Seconds from ``start`` to ``end`` leaving out Saturdays and Sundays
    (UTC): Friday's data is not late on Sunday."""
    if end <= start:
        return 0.0
    total = 0.0
    cursor = start
    while cursor < end:
        next_day = (cursor + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        step_end = min(next_day, end)
        if cursor.weekday() < 5:
            total += (step_end - cursor).total_seconds()
        cursor = step_end
    return total


@dataclass(frozen=True)
class Deliveries:
    sent: int
    failed: int
    #: Waiting past ``[status_board] delivery_pending_minutes`` (not held by
    #: quiet hours).
    late: int


def recent_deliveries(
    state: Any, channel: str, *, now: datetime, window_hours: float, pending_minutes: float
) -> Deliveries:
    """Sent, failed and late deliveries of ``channel`` in the last
    ``window_hours``, from its newest rows only."""
    rows = state.sql(
        "SELECT status, deferred, created_at, updated_at FROM notification_deliveries"
        " WHERE channel = ? ORDER BY id DESC LIMIT ?",
        [channel, DELIVERY_ROWS],
    )
    since = now - timedelta(hours=window_hours)
    late_before = now - timedelta(minutes=pending_minutes)
    sent = failed = late = 0
    for row in rows:
        status = str(row["status"])
        if status == "pending" and not row["deferred"]:
            created = parse_time(row["created_at"])
            late += created is not None and created < late_before
            continue
        updated = parse_time(row["updated_at"])
        if updated is None or updated < since:
            continue
        if status == "sent":
            sent += 1
        elif status in ("failed", "dead"):
            failed += 1
    return Deliveries(sent=sent, failed=failed, late=late)


def delivery_result(found: Deliveries, *, degraded_at: float) -> tuple[ComponentState, str]:
    """``(state, message)`` from the recent deliveries of one channel."""
    total = found.sent + found.failed
    if total and found.failed == total:
        return "down", "Every recent delivery failed."
    if total and found.failed / total > degraded_at:
        return "degraded", "Some recent deliveries failed."
    if found.late:
        return "degraded", "Some messages are waiting longer than usual to go out."
    if found.failed:
        return "up", "Messages go out. A few recent deliveries failed and are retried."
    return "up", "Messages go out."
