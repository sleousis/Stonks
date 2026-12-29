"""Read the monitor's alerts and send the warnings to admins.

One pass (the ``platform_alerts`` job, every 5 minutes):

1. ``GET <monitor_url>/alerts`` with the monitor token.
2. While the deployer is updating, send nothing (a restart is not a fault).
3. Each active **warning** goes to every admin once per episode: the
   dedupe key carries the alert's start time, so a warning that clears and
   comes back is a new message, and one that stays is never repeated.
4. Each cleared warning that was sent gets one "back to normal" note.
5. The newest backup older than ``[status_board] backup_late_hours`` is a
   warning too, once per newest backup.

Critical alerts are left to the status page (Gatus to Telegram), which
works with the app dead; sending them here too would double them.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.platform_alerts.settings import MONITOR_TOKEN_ENV, PlatformAlertsSettings

__all__ = [
    "MonitorAlert",
    "MonitorAlerts",
    "MonitorUnavailable",
    "PassResult",
    "alert_events",
    "backup_event",
    "fetch_alerts",
    "parse_alerts",
    "run_pass",
]

_log = get_logger("stonks.platform_alerts")

#: Where an admin reads the detail (the Health page).
DEEP_LINK = "/health"
#: The dedupe key prefix of every platform warning.
KEY_PREFIX = "platform"
#: Shortest token the monitor accepts (``platform_monitor.settings``).
MIN_TOKEN_LENGTH = 24


class MonitorUnavailable(RuntimeError):
    """The monitor did not answer, refused the token or sent no alerts.
    The message never holds the token."""


@dataclass(frozen=True)
class MonitorAlert:
    key: str
    level: str
    title: str
    body: str
    since: str
    cleared_at: str | None = None


@dataclass(frozen=True)
class MonitorAlerts:
    updating: bool
    active: tuple[MonitorAlert, ...] = ()
    cleared: tuple[MonitorAlert, ...] = ()


@dataclass
class PassResult:
    status: str  # sent | updating
    sent: list[str] = field(default_factory=list)
    cleared: list[str] = field(default_factory=list)
    warnings: int = 0
    criticals: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "sent": len(self.sent),
            "cleared": len(self.cleared),
            "warnings": self.warnings,
            "criticals": self.criticals,
        }


# ---- reading the monitor ---------------------------------------------------------------


def _alert(raw: Any) -> MonitorAlert | None:
    if not isinstance(raw, Mapping):
        return None
    try:
        return MonitorAlert(
            key=str(raw["key"]),
            level=str(raw["level"]),
            title=str(raw["title"]),
            body=str(raw.get("body") or ""),
            since=str(raw["since"]),
            cleared_at=None if raw.get("cleared_at") is None else str(raw["cleared_at"]),
        )
    except KeyError:
        return None


def parse_alerts(body: Any) -> MonitorAlerts:
    """The monitor's ``/alerts`` answer; rows it cannot read are dropped."""
    if not isinstance(body, Mapping) or not isinstance(body.get("active"), list):
        raise MonitorUnavailable("the monitor's answer has no alert list")
    active = tuple(a for a in map(_alert, body.get("active") or []) if a is not None)
    cleared = tuple(a for a in map(_alert, body.get("cleared") or []) if a is not None)
    return MonitorAlerts(updating=bool(body.get("updating")), active=active, cleared=cleared)


def monitor_token(environ: Mapping[str, str] | None = None) -> str | None:
    env = os.environ if environ is None else environ
    token = (env.get(MONITOR_TOKEN_ENV) or "").strip()
    return token if len(token) >= MIN_TOKEN_LENGTH else None


def fetch_alerts(settings: PlatformAlertsSettings, token: str) -> MonitorAlerts:
    """``GET /alerts`` with the standard library (the monitor's own idiom):
    loopback, no redirects followed, a short timeout."""
    url = settings.monitor_url.rstrip("/") + "/alerts"
    request = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(request, timeout=settings.timeout_seconds) as response:
            raw = response.read(_MAX_BYTES + 1)
    except urllib.error.HTTPError as exc:
        raise MonitorUnavailable(f"the monitor answered {exc.code}") from None
    except (OSError, ValueError) as exc:
        raise MonitorUnavailable(f"the monitor did not answer ({type(exc).__name__})") from None
    if len(raw) > _MAX_BYTES:
        raise MonitorUnavailable("the monitor's answer is too large")
    try:
        body = json.loads(raw)
    except ValueError:
        raise MonitorUnavailable("the monitor's answer is not JSON") from None
    return parse_alerts(body)


#: The largest ``/alerts`` answer read (a few hundred alerts at most).
_MAX_BYTES = 1024 * 1024


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# ---- events -------------------------------------------------------------------------------


def _open_key(alert: MonitorAlert) -> str:
    return f"{KEY_PREFIX}:{alert.key}:{alert.since}"


#: The runbook of each monitor warning kind (REQ-OPS-HLT-12). The rest
#: get the general one.
RUNBOOKS: dict[str, str] = {
    "disk_low": "docs/runbooks/disk-full.md",
    "disk_trend": "docs/runbooks/disk-full.md",
    "deployer_silent": "docs/runbooks/deploy-failed.md",
}


#: The same general runbook as ``production.health.GENERAL_RUNBOOK``.
GENERAL_RUNBOOK = "docs/runbooks/health-check-failed.md"


def runbook_for(key: str) -> str:
    return RUNBOOKS.get(key.split(":", 1)[0], GENERAL_RUNBOOK)


def alert_events(alerts: MonitorAlerts) -> list[Event]:
    """One warning event per active warning (criticals are Gatus's). The
    body says what broke, that nothing was stopped, and the runbook."""
    return [
        Event(
            category="system",
            level="warning",
            title=a.title,
            body=(
                f"{a.body} Nothing was stopped. Details on the Health page."
                f" Runbook: {runbook_for(a.key)}"
            ),
            audience=Audience.admins(),
            dedupe_key=_open_key(a),
            deep_link=DEEP_LINK,
        )
        for a in alerts.active
        if a.level == "warning"
    ]


def cleared_event(alert: MonitorAlert) -> Event:
    return Event(
        category="system",
        level="info",
        title=f"Back to normal: {alert.title[0].lower()}{alert.title[1:]}",
        body="The platform monitor no longer sees this.",
        audience=Audience.admins(),
        dedupe_key=_open_key(alert) + ":cleared",
        deep_link=DEEP_LINK,
    )


def backup_event(newest: datetime | None, now: datetime, late_hours: float) -> Event | None:
    """A warning when the newest backup is older than ``late_hours``; none
    when there is no backup yet (the status page shows that)."""
    if newest is None or now - newest <= timedelta(hours=late_hours):
        return None
    hours = int((now - newest).total_seconds() // 3600)
    return Event(
        category="system",
        level="warning",
        title="The last backup is old",
        body=(
            f"The newest backup is {hours} hours old. Nothing was stopped. Check the backup job"
            " on the Schedule page. Runbook: docs/runbooks/restore.md"
        ),
        audience=Audience.admins(),
        dedupe_key=f"{KEY_PREFIX}:backup_late:{newest.isoformat()}",
        deep_link="/ops/schedule",
    )


# ---- one pass -------------------------------------------------------------------------------


def run_pass(
    alerts: MonitorAlerts,
    publish: Callable[[Event], Any],
    was_sent: Callable[[str], bool],
    backup: Event | None = None,
) -> PassResult:
    """Send what is due. ``was_sent(dedupe_key)`` says whether the opening
    message of an episode went out (so a clear is only told when it did).
    A failed send is logged and never raises."""
    result = PassResult(
        status="updating" if alerts.updating else "sent",
        warnings=sum(1 for a in alerts.active if a.level == "warning"),
        criticals=sum(1 for a in alerts.active if a.level == "critical"),
    )
    if alerts.updating:
        return result
    events = alert_events(alerts)
    if backup is not None:
        events.append(backup)
    for event in events:
        if _send(publish, event):
            result.sent.append(event.dedupe_key or "")
    for alert in alerts.cleared:
        if alert.level != "warning" or not was_sent(_open_key(alert)):
            continue
        event = cleared_event(alert)
        if _send(publish, event):
            result.cleared.append(event.dedupe_key or "")
    return result


def _send(publish: Callable[[Event], Any], event: Event) -> bool:
    try:
        out = publish(event)
    except Exception as exc:
        _log.error("platform_alerts.send_failed", dedupe_key=event.dedupe_key, error=str(exc))
        return False
    # a PublishResult with no new rows means every admin had it already
    ids = getattr(out, "notification_ids", None)
    return bool(ids) if ids is not None else True
