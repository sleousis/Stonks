"""The ``platform_alerts`` scheduler job: one :func:`run_pass` with the real
monitor, router and backup folder. It never raises: a missing token or a
silent monitor is a skip (the status page alerts on a silent monitor)."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any, Literal

from stonks.logging import get_logger
from stonks.platform_alerts.service import (
    MonitorAlerts,
    MonitorUnavailable,
    backup_event,
    fetch_alerts,
    monitor_token,
    run_pass,
)
from stonks.platform_alerts.settings import PlatformAlertsSettings

__all__ = ["newest_backup", "run_job"]

_log = get_logger("stonks.platform_alerts.job")

Fetch = Callable[[PlatformAlertsSettings, str], MonitorAlerts]


def newest_backup(settings: Any) -> datetime | None:
    """The newest backup's time, while a scheduled backup job is on."""
    jobs = getattr(getattr(settings, "scheduler", None), "jobs", [])
    if not any(j.action == "backup" and j.enabled for j in jobs):
        return None
    from stonks.ops import backup as backup_store

    try:
        refs = backup_store.configured_target(settings).list()
    except OSError as exc:
        _log.warning("platform_alerts.backup_list_failed", error=type(exc).__name__)
        return None
    return refs[0].created_at if refs else None


def run_job(
    settings: Any,
    now: datetime,
    *,
    fetch: Fetch = fetch_alerts,
    environ: Mapping[str, str] | None = None,
    publish: Callable[[Any], Any] | None = None,
) -> tuple[Literal["succeeded", "skipped"], dict[str, Any]]:
    """``(status, detail)`` for the job run: ``succeeded`` or ``skipped``."""
    cfg: PlatformAlertsSettings = settings.platform_alerts
    if not cfg.enabled:
        return "skipped", {"reason": "off"}
    token = monitor_token(environ)
    if token is None:
        return "skipped", {"reason": "no_monitor_token"}
    try:
        alerts = fetch(cfg, token)
    except MonitorUnavailable as exc:
        _log.warning("platform_alerts.monitor_unavailable", error=str(exc))
        return "skipped", {"reason": "monitor_unavailable"}
    backup = None
    if cfg.backup_warning:
        backup = backup_event(newest_backup(settings), now, settings.status_board.backup_late_hours)

    from stonks.notify.router import configured_router
    from stonks.store.state import SqliteState

    state = SqliteState(settings.state.path)
    try:

        def was_sent(key: str) -> bool:
            rows = state.sql(
                "SELECT 1 FROM notification_outbox WHERE dedupe_key = ? LIMIT 1", [key]
            )
            return bool(rows)

        send = publish if publish is not None else configured_router(state).publish
        result = run_pass(alerts, send, was_sent, backup)
    finally:
        state.close()
    detail = result.as_dict()
    if result.status == "updating":
        detail["reason"] = "updating"
        return "skipped", detail
    return "succeeded", detail
