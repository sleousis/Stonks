"""Health checks on how data gets into the lake: can the lake be opened,
does the backfill move, how old is each scheduled data job's last success.
Called by :func:`stonks.production.health.check_health`."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any

from stonks.store.state import SqliteState

if TYPE_CHECKING:
    from stonks.config import HealthConfig
    from stonks.production.health import HealthCheck


def lake_open_check(problem: str | None) -> HealthCheck:
    """``lake_open`` (REQ-DATA-STORE-14): the lake file opens. ``problem``
    names the file and why it does not."""
    from stonks.production.health import HealthCheck

    return HealthCheck(name="lake_open", ok=problem is None, detail=problem or "open")


def backfill_stalled_check(settings: Any, config: HealthConfig, now: datetime) -> HealthCheck:
    """``backfill_stalled`` (REQ-DATA-BF-13): a running backfill listed or
    stored nothing for ``stalled_backfill_minutes``. Waiting for the budget
    reset or for a retry that is not due is not a stall, and a run whose
    process is gone is over. Never opens the operational halt."""
    from stonks.ingest.backfill.pulse import read_pulse
    from stonks.production.health import HealthCheck

    name = "backfill_stalled"
    pulse = read_pulse(settings.state.path)
    if pulse is None or not pulse.active:
        return HealthCheck(name=name, ok=True, detail="not running")
    minutes = int(pulse.quiet_seconds(now) // 60)
    if minutes < config.stalled_backfill_minutes:
        return HealthCheck(name=name, ok=True, detail="moving")
    return HealthCheck(
        name=name,
        ok=False,
        detail=(
            f"running, but nothing was stored for {minutes} min "
            f"(limit {config.stalled_backfill_minutes} min)"
        ),
        # the minutes grow on every run: one stall alerts once
        alert_key=f"no progress since {pulse.moved_at.isoformat(timespec='seconds')}",
    )


def data_job_checks(
    state: SqliteState, settings: Any, config: HealthConfig, now: datetime
) -> list[HealthCheck]:
    """``data_job:<job>`` (REQ-DATA-FRESH-9): the age of each scheduled data
    job's last success. An old or missing success is a warning: the
    deadline watchdog alerts, and ``freshness`` halts."""
    from stonks.production.health import HealthCheck
    from stonks.scheduling.data_jobs import data_job_ages

    if not settings.scheduler.enabled:
        return []
    checks: list[HealthCheck] = []
    for job in data_job_ages(state, settings.scheduler):
        name = f"data_job:{job.job}"
        age = job.age(now)
        if age is None or job.last_success_at is None:
            # a job with nothing to do here (no gateway, no universe) skips
            failed = job.last_status == "failed"
            detail = "never succeeded" if failed else "not run yet"
            if job.last_status == "skipped":
                detail = "nothing to do here so far"
            checks.append(HealthCheck(name=name, ok=not failed, detail=detail, warning=failed))
            continue
        late = age.days > config.max_data_job_age_days and job.last_status != "skipped"
        detail = f"last success {job.last_success_at:%Y-%m-%d %H:%M} UTC ({_age(age.total_seconds())} old"
        detail += f", max {config.max_data_job_age_days}d)" if late else ")"
        if job.last_status == "failed":
            detail += ", the newest run failed"
        ok = not late and job.last_status != "failed"
        checks.append(HealthCheck(name=name, ok=ok, detail=detail, warning=not ok))
    return checks


def _age(seconds: float) -> str:
    if seconds < 3600:
        return f"{int(seconds // 60)}m"
    if seconds < 48 * 3600:
        return f"{int(seconds // 3600)}h"
    return f"{int(seconds // 86400)}d"
