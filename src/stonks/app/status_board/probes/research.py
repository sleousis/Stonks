"""Research: the lab job queue and the scheduler."""

from __future__ import annotations

from datetime import timedelta

from stonks.app.degraded import LAB_JOB_KINDS
from stonks.app.status_board.probes._common import parse_time
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe


@status_probe("lab", name="Lab queue", group="research", order=30)
def lab(env: ProbeEnv) -> ProbeResult:
    """Queued and running lab jobs, the oldest wait, and jobs with no progress."""
    kinds = sorted(LAB_JOB_KINDS)
    marks = ", ".join("?" * len(kinds))
    with env.services.context.state() as state:
        rows = state.sql(
            "SELECT status, COUNT(*) AS n, MIN(created_at) AS oldest FROM jobs"
            f" WHERE status IN ('queued', 'running') AND kind IN ({marks}) GROUP BY status",
            kinds,
        )
    by = {str(r["status"]): r for r in rows}
    running = int(by["running"]["n"]) if "running" in by else 0
    oldest = parse_time(by["queued"]["oldest"]) if "queued" in by else None
    wait = max(0.0, (env.now - oldest).total_seconds()) if oldest else 0.0
    cfg = env.config
    if oldest is not None and running == 0 and wait > cfg.queue_down_minutes * 60:
        return ProbeResult("down", "Lab jobs are waiting and none is running.")
    minutes = env.settings.production.health.stalled_lab_job_minutes
    stalled = env.services.runner.store.stalled(
        LAB_JOB_KINDS, since=env.now - timedelta(minutes=minutes)
    )
    if stalled:
        return ProbeResult("degraded", "A lab job has made no progress for a while.")
    if oldest is not None and wait > cfg.queue_slow_minutes * 60:
        return ProbeResult("degraded", "Lab jobs wait longer than usual to start.")
    return ProbeResult("up", "Lab jobs start and make progress.")


@status_probe("scheduler", name="Scheduler", group="research", order=31, audience="everyone")
def scheduler(env: ProbeEnv) -> ProbeResult:
    """The scheduler's heartbeat and each job's last run."""
    view = env.services.schedule.overview(limit=50)
    latest: dict[str, str] = {}
    for run in view.recent:  # newest first
        latest.setdefault(run.job_name, run.status)
    if not view.running:
        return ProbeResult("down", "The scheduler has not checked in lately.")
    if any(status == "failed" for status in latest.values()):
        return ProbeResult("degraded", "A scheduled job failed on its last run.")
    return ProbeResult("up", "Scheduled jobs run on time.")
