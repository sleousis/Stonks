"""The age of the newest local backup, for health (REQ-OPS-BAK-23).

Every stored local backup passed verification before it was kept
(:func:`stonks.ops.backup.run_backup`), so the newest one in the backup
folder is the newest verified one. Health fails when:

- the newest is older than ``[status_board] backup_late_hours`` (26 hours
  by default), so a nightly backup was missed,
- the last backup attempt failed after the newest good one.

No local backup at all is a warning, not a failure: a new install has
none until its first nightly backup, and a failed first attempt still
fails.

A failing health report sends one alert to the admins, then a daily
reminder while it lasts (``production.health.notify_health_change``).
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from stonks.store.state import SqliteState


@dataclass(frozen=True)
class LocalBackupHealth:
    ok: bool
    detail: str
    #: Age of the newest local backup, ``None`` when there is none.
    age_hours: float | None
    #: Stays the same while the same problem lasts, so the health alert
    #: goes out once and not on every run as the age grows.
    alert_key: str | None = None
    #: Worth fixing, never unhealthy (no backup yet on a new install).
    warning: bool = False


def local_backup_health(
    settings: Any, *, now: datetime, state: SqliteState | None = None
) -> LocalBackupHealth:
    from stonks.ops.backup import configured_target

    late = float(settings.status_board.backup_late_hours)
    refs = configured_target(settings).list()
    failure = _last_failure(state) if state is not None else None
    newest = refs[0] if refs else None
    if newest is None:
        if failure is not None:
            detail = f"no local backup yet. Last attempt failed: {failure[1]}"
            return LocalBackupHealth(False, detail, None, "failed before any backup")
        return LocalBackupHealth(False, "no local backup yet", None, "none", warning=True)
    age = max(0.0, (_utc(now) - _utc(newest.created_at)).total_seconds() / 3600)
    detail = f"newest verified local backup {newest.id} is {age:.1f}h old (fails after {late:g}h)"
    # Audit times are whole seconds.
    if failure is not None and failure[0] >= _utc(newest.created_at).replace(microsecond=0):
        return LocalBackupHealth(
            False, f"{detail}. Last attempt failed: {failure[1]}", age, f"failed after {newest.id}"
        )
    ok = age <= late
    return LocalBackupHealth(ok, detail, age, None if ok else f"late: {newest.id}")


def _last_failure(state: SqliteState) -> tuple[datetime, str] | None:
    """The newest ``backup.create`` audit row when it failed."""
    rows = state.sql(
        "SELECT created_at, details_json FROM audit_log WHERE action = 'backup.create'"
        " ORDER BY id DESC LIMIT 1"
    )
    if not rows:
        return None
    try:
        details = json.loads(rows[0]["details_json"] or "{}")
    except ValueError:
        return None
    if details.get("outcome") != "failed":
        return None
    try:
        when = _utc(datetime.fromisoformat(str(rows[0]["created_at"])))
    except ValueError:
        return None
    return when, str(details.get("error") or "unknown error")[:200]


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)
