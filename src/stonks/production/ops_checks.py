"""Health checks on how the install itself runs, for :func:`check_health`.

- ``scheduler_heartbeat`` (REQ-OPS-HLT-14): fails when the scheduler's
  heartbeat is older than ``scheduler_heartbeat_minutes`` or the scheduler
  stopped. Passes before any scheduler ran here. The heartbeat has its own
  thread, so a long job keeps it fresh and a run left ``running`` by a
  crash never hides a dead scheduler.
- ``missed_fires`` (REQ-OPS-DEP-20): warns when a scheduled run started
  more than ``late_fire_minutes`` after its time within
  ``late_fire_lookback_hours``. The usual cause is a machine that slept.
- ``outside_watch`` (REQ-OPS-HLT-10): warns while a scheduler runs here and
  nothing outside the machine is told that it lives.
- ``power`` (REQ-QUAL-PORT-7): warns while the machine runs on its battery
  or UPS, and when ``expect_power_backup`` is on and there is none.
- ``access_rates`` (REQ-QUAL-OBS-6): sign-ups and failed sign-ins in the
  last 24 hours. Warns at ``failed_signin_warn_per_day`` failures.
- ``vendor_budget`` (REQ-QUAL-OBS-6): vendor calls left today under the
  backfill's daily budget and the vendor's own limit. Warns at zero.

None of them opens the operational halt.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

from stonks.config import HealthConfig
from stonks.ops.power import PowerReader, read_power
from stonks.production.health import HealthCheck
from stonks.store.state import SqliteState

_DAY = timedelta(hours=24)


def scheduler_heartbeat_check(
    state: SqliteState, config: HealthConfig, now: datetime
) -> HealthCheck:
    name = "scheduler_heartbeat"
    rows = state.sql(
        "SELECT heartbeat_at, stopped_at FROM scheduler_instances"
        " ORDER BY started_at DESC, heartbeat_at DESC LIMIT 1"
    )
    if not rows:
        return HealthCheck(name=name, ok=True, detail="no scheduler has run here yet")
    if rows[0]["stopped_at"]:
        stopped = _parse(rows[0]["stopped_at"])
        return HealthCheck(
            name=name,
            ok=False,
            detail=f"the scheduler stopped at {stopped:%Y-%m-%d %H:%M} UTC, so no job runs",
            alert_key="stopped",
        )
    age = now - _parse(rows[0]["heartbeat_at"])
    minutes = int(age.total_seconds() // 60)
    limit = config.scheduler_heartbeat_minutes
    if age > timedelta(minutes=limit):
        return HealthCheck(
            name=name,
            ok=False,
            detail=f"no scheduler heartbeat for {minutes} minutes (limit {limit})",
            alert_key="no heartbeat",
        )
    return HealthCheck(name=name, ok=True, detail=f"heartbeat {int(age.total_seconds())}s ago")


def missed_fires_check(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    name = "missed_fires"
    since = now - timedelta(hours=config.late_fire_lookback_hours)
    rows = state.sql(
        "SELECT job_name, scheduled_for, started_at FROM scheduled_runs"
        " WHERE scheduled_for >= ? ORDER BY scheduled_for",
        [since.astimezone(UTC).isoformat(timespec="microseconds")],
    )
    limit = timedelta(minutes=config.late_fire_minutes)
    late: list[str] = []
    for r in rows:
        due, started = _parse(r["scheduled_for"]), _parse(r["started_at"])
        if due < since or started - due <= limit:
            continue
        late.append(
            f"{r['job_name']} due {due:%m-%d %H:%M} UTC started {_span(started - due)} late"
        )
    if not late:
        return HealthCheck(name=name, ok=True, detail="every scheduled run started on time")
    return HealthCheck(
        name=name,
        ok=False,
        warning=True,
        detail=(
            ". ".join(late[:5])
            + ". The machine probably slept or the app was down. Keep it awake in market hours"
        ),
    )


def outside_watch_check(
    state: SqliteState, scheduler: Any, env: Mapping[str, str] | None = None
) -> HealthCheck:
    """Only says whether an address is set. Whether the pings arrive is what
    the outside monitor itself reports."""
    from stonks.scheduling.config import alive_ping_url

    name = "outside_watch"
    if not state.sql("SELECT 1 FROM scheduler_instances LIMIT 1"):
        return HealthCheck(name=name, ok=True, detail="no scheduler has run here yet")
    if alive_ping_url(scheduler, env) is not None:
        return HealthCheck(name=name, ok=True, detail="an outside check is told every few minutes")
    return HealthCheck(
        name=name,
        ok=False,
        warning=True,
        detail=(
            "nothing outside this machine notices when it is off."
            " Set HC_PING_SCHEDULER (docs/deploy.md, Outside check)"
        ),
    )


def power_check(config: HealthConfig, read: PowerReader = read_power) -> HealthCheck | None:
    """``None`` when there is nothing to say: no battery, and none expected."""
    name = "power"
    status = read()
    if status is not None and not status.on_mains:
        return HealthCheck(
            name=name,
            ok=False,
            warning=True,
            detail=(
                f"the machine runs on backup power with {status.percent}% left."
                " Trading stops when it runs out"
            ),
            alert_key="on battery",
        )
    if status is not None and status.backup:
        return HealthCheck(
            name=name, ok=True, detail=f"on mains, with backup power at {status.percent}%"
        )
    if not config.expect_power_backup:
        return None
    return HealthCheck(
        name=name,
        ok=False,
        warning=True,
        detail="the system sees no UPS. Connect one by USB, so a power cut does not stop trading",
    )


def access_rates_check(state: SqliteState, config: HealthConfig, now: datetime) -> HealthCheck:
    since = (now - _DAY).astimezone(UTC).isoformat(timespec="seconds")
    signups = state.sql(
        "SELECT COUNT(*) AS n FROM users WHERE origin = 'self' AND created_at >= ?", [since]
    )[0]["n"]
    failed = state.sql(
        "SELECT COUNT(*) AS n FROM login_attempts WHERE success = 0 AND stage <> 'token'"
        " AND created_at >= ?",
        [since],
    )[0]["n"]
    detail = (
        f"{signups} {_plural(signups, 'sign-up')} and {failed} failed"
        f" {_plural(failed, 'sign-in')} in the last 24 hours"
    )
    if failed >= config.failed_signin_warn_per_day:
        return HealthCheck(
            name="access_rates",
            ok=False,
            warning=True,
            detail=f"{detail}. Someone may be guessing passwords",
        )
    return HealthCheck(name="access_rates", ok=True, detail=detail)


def vendor_budget_check(state: SqliteState, settings: Any, now: datetime) -> HealthCheck:
    budget = int(settings.ingest.backfill.daily_budget)
    rows = state.sql(
        "SELECT calls, vendor_used, vendor_limit FROM backfill_calls WHERE day = ?",
        [now.astimezone(UTC).date().isoformat()],
    )
    used, ceiling = 0, budget
    if rows:
        r = rows[0]
        used = max(int(r["calls"] or 0), int(r["vendor_used"] or 0))
        if r["vendor_limit"]:
            ceiling = min(budget, int(r["vendor_limit"]))
    left = max(0, ceiling - used)
    detail = f"{left} of {ceiling} vendor calls left today"
    if left == 0:
        return HealthCheck(
            name="vendor_budget",
            ok=False,
            warning=True,
            detail=f"{detail}. Data updates wait for the reset at midnight UTC",
        )
    return HealthCheck(name="vendor_budget", ok=True, detail=detail)


def _parse(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)


def _span(delta: timedelta) -> str:
    minutes = int(delta.total_seconds() // 60)
    return f"{minutes // 60}h" if minutes >= 120 else f"{minutes}m"


def _plural(n: int, word: str) -> str:
    return word if n == 1 else f"{word}s"
