"""Platform: the state database and backups."""

from __future__ import annotations

import time

from stonks.app.status_board.probes._common import parse_time
from stonks.app.status_board.registry import ProbeEnv, ProbeResult, status_probe
from stonks.ops import backup as backup_store
from stonks.store import state as state_store


@status_probe("state_db", name="State database", group="platform", order=70, on_error="down")
def state_db(env: ProbeEnv) -> ProbeResult:
    """A timed ``SELECT 1`` and the slow queries the app logged lately."""

    started = time.monotonic()
    with env.services.context.state() as state:
        state.sql("SELECT 1 AS ok")
    took = time.monotonic() - started
    if took > state_store.BUSY_TIMEOUT_SECONDS:
        return ProbeResult("down", "The state database is locked.")
    minutes = env.settings.production.health.slow_query_window_minutes
    if took > env.config.state_slow_seconds or state_store.recent_slow_queries(
        within_seconds=minutes * 60.0
    ):
        return ProbeResult("degraded", "The state database answers slowly.")
    return ProbeResult("up", "The state database answers.")


@status_probe(
    "backups",
    name="Backups",
    group="platform",
    order=71,
    refresh="backups_refresh_seconds",
)
def backups(env: ProbeEnv) -> ProbeResult:
    """The newest backup under the configured folder."""

    jobs = env.services.schedule.overview(limit=1).jobs
    if not any(j.action == "backup" and not j.off_reason for j in jobs):
        return ProbeResult("off", "Scheduled backups are off.")
    refs = backup_store.configured_target(env.settings).list()
    newest = parse_time(refs[0].created_at) if refs else None
    if newest is None:
        # a fresh install before its first scheduled backup
        return ProbeResult("degraded", "No backup has been made yet.")
    age = max(0.0, (env.now - newest).total_seconds())
    cfg = env.config
    if age > cfg.backup_down_hours * 3600:
        return ProbeResult("down", "The newest backup is several days old.")
    if age > cfg.backup_late_hours * 3600:
        return ProbeResult("degraded", "The newest backup is more than a day old.")
    return ProbeResult("up", "Backups are current.")


@status_probe(
    "offsite_backups",
    name="Backups off the machine",
    group="platform",
    order=72,
    refresh="backups_refresh_seconds",
)
def offsite_backups(env: ProbeEnv) -> ProbeResult:
    """The newest encrypted copy in the ``[backup.offsite]`` bucket, from
    the last push's status file (no network)."""

    from stonks.ops.offsite.service import read_status

    cfg = env.settings.backup.offsite
    if not cfg.enabled:
        return ProbeResult("off", "Backups off the machine are not set up.")
    status = read_status(env.settings)
    newest = status.newest_time
    if newest is None:
        return ProbeResult("degraded", "No backup has been sent off the machine yet.")
    age = max(0.0, (env.now - newest).total_seconds())
    if age > cfg.stale_hours * 3600:
        return ProbeResult("down", "The newest backup off the machine is too old.")
    if status.last_error:
        return ProbeResult("degraded", "The last copy off the machine failed.")
    if age > (cfg.rpo_hours + 2) * 3600:
        return ProbeResult("degraded", "The newest backup off the machine is more than a day old.")
    return ProbeResult("up", "Backups off the machine are current.")
