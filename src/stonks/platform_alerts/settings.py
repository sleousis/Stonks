"""``[platform_alerts]``: where the app reads the platform monitor's alerts
(docs/monitoring.md "Alerts"). The monitor's token is never TOML: it comes
from ``STONKS_MONITOR_TOKEN`` (or ``STONKS_MONITOR_TOKEN_FILE``)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["MONITOR_TOKEN_ENV", "PlatformAlertsSettings"]

#: The monitor's bearer token, shared with the monitor and the status page.
MONITOR_TOKEN_ENV = "STONKS_MONITOR_TOKEN"


class PlatformAlertsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Off: the job skips. On with no monitor token: it skips too.
    enabled: bool = True
    #: The monitor's address. Env: ``STONKS_MONITOR_URL``. From a container
    #: on the PC this is the Windows host's loopback (mirrored networking)
    #: or ``http://host.docker.internal:8096``.
    monitor_url: str = Field(default="http://127.0.0.1:8096", pattern=r"^https?://\S+$")
    timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    #: Also warn when the newest backup is older than
    #: ``[status_board] backup_late_hours`` (26 h by default).
    backup_warning: bool = True
