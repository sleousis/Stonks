"""When a delivery worker last ran, and what waits or died (REQ-NOTIF-OPS-2).

The worker writes one row, ``notification_heartbeat``, at most every
:data:`BEAT_SECONDS`. The health report and any other process read it with
:func:`read_delivery_status`, so a machine with no worker shows as such.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.notify.heartbeat")

BEAT_SECONDS = 30.0


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


class Heartbeat:
    """The writer side, owned by one worker."""

    def __init__(self, state: SqliteState) -> None:
        self._state = state
        self._last: datetime | None = None

    def beat(self, now: datetime) -> None:
        """Record that a worker runs. Never raises: a missed beat must not
        stop a delivery."""
        if self._last is not None and 0 <= (now - self._last).total_seconds() < BEAT_SECONDS:
            return
        try:
            self._state.execute(
                "INSERT INTO notification_heartbeat (id, last_pass_at) VALUES (1, ?)"
                " ON CONFLICT (id) DO UPDATE SET last_pass_at = excluded.last_pass_at",
                [_iso(now)],
            )
            self._last = now
        except sqlite3.Error as exc:
            _log.warning("notify.heartbeat_failed", error_type=type(exc).__name__)


@dataclass(frozen=True)
class DeliveryStatus:
    #: When a worker last ran, or ``None`` when none ever did.
    last_pass_at: datetime | None
    #: Deliveries and account emails due for longer than the limit and
    #: still not sent.
    waiting: int
    #: Deliveries given up in the last day, per channel (account emails
    #: count as ``email``).
    dead: dict[str, int] = field(default_factory=dict)
    #: When a delivery last went out, or ``None`` when none ever did.
    last_sent_at: datetime | None = None
    #: Deliveries due for longer than ``stalled_minutes`` while none was
    #: sent for as long (REQ-NOTIF-OPS-3). Zero when delivery works.
    stalled: int = 0


def read_delivery_status(
    state: SqliteState,
    *,
    now: datetime,
    waiting_minutes: float,
    dead_hours: float = 24.0,
    stalled_minutes: float = 30.0,
) -> DeliveryStatus:
    beat = state.sql("SELECT last_pass_at FROM notification_heartbeat WHERE id = 1")
    # ``next_attempt_at`` is when a row is due: the retry time of a failed
    # one, the end of quiet hours of a held one. A row being sent carries
    # its lease there, so one whose worker died counts once the lease is over.
    waiting = state.sql(
        "SELECT COUNT(*) AS n FROM notification_deliveries"
        " WHERE status IN ('pending', 'deferred', 'failed', 'sending') AND next_attempt_at < ?",
        [_iso(now - timedelta(minutes=waiting_minutes))],
    )
    dead = state.sql(
        "SELECT channel, COUNT(*) AS n FROM notification_deliveries"
        " WHERE status = 'dead' AND updated_at >= ? GROUP BY channel ORDER BY channel",
        [_iso(now - timedelta(hours=dead_hours))],
    )
    # The worker sends the account emails too. A dead one keeps the lease of
    # its last try in ``next_attempt_at``, so that says when it was given up.
    [mail] = state.sql(
        "SELECT COALESCE(SUM(status IN ('pending', 'failed', 'sending')"
        " AND next_attempt_at < ?), 0) AS waiting,"
        " COALESCE(SUM(status = 'dead' AND next_attempt_at >= ?), 0) AS dead"
        " FROM account_emails WHERE status <> 'sent'",
        [_iso(now - timedelta(minutes=waiting_minutes)), _iso(now - timedelta(hours=dead_hours))],
    )
    given_up = {str(r["channel"]): int(r["n"]) for r in dead}
    if mail["dead"]:
        given_up["email"] = given_up.get("email", 0) + int(mail["dead"])
    [sent] = state.sql(
        "SELECT MAX(sent_at) AS at FROM notification_deliveries WHERE status = 'sent'"
    )
    last_sent = datetime.fromisoformat(sent["at"]) if sent["at"] else None
    since = now - timedelta(minutes=stalled_minutes)
    stalled = 0
    if last_sent is None or last_sent < since:
        # Due and still queued since before the window: a row held by quiet
        # hours or a burst counts only once its time came. A retry counts
        # however often it was put off: none of its attempts went through.
        [row] = state.sql(
            "SELECT COUNT(*) AS n FROM notification_deliveries"
            " WHERE created_at <= ? AND ((status IN ('pending', 'failed', 'sending'))"
            "   OR (status = 'deferred' AND next_attempt_at <= ?))",
            [_iso(since), _iso(since)],
        )
        stalled = int(row["n"])
    return DeliveryStatus(
        last_pass_at=datetime.fromisoformat(beat[0]["last_pass_at"]) if beat else None,
        waiting=int(waiting[0]["n"]) + int(mail["waiting"]),
        dead=dict(sorted(given_up.items())),
        last_sent_at=last_sent,
        stalled=stalled,
    )
