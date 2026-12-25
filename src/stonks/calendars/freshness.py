"""Whether the stored calendars are current (REQ-UNIV-CAL-21).

The ``calendars_refresh`` job runs daily at 06:00 UTC. The calendars are
stale when no refresh has stored events for over :data:`STALE_AFTER`: one
missed run plus two hours of slack, so a slow morning run never reads as
stale.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

#: How long after the last good refresh the calendars count as stale.
STALE_AFTER = timedelta(hours=26)


def is_stale(refreshed_at: datetime | None, now: datetime) -> bool:
    """``True`` when the calendars were never refreshed, or last refreshed
    more than :data:`STALE_AFTER` before ``now``. Naive stamps are UTC."""
    if refreshed_at is None:
        return True
    last = refreshed_at if refreshed_at.tzinfo else refreshed_at.replace(tzinfo=UTC)
    current = now if now.tzinfo else now.replace(tzinfo=UTC)
    return current - last > STALE_AFTER
