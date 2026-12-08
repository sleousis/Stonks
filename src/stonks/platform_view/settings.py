"""``[platform]`` settings: where the console's Platform tab reads the native
monitor. The monitor's token never lives here: it is ``STONKS_MONITOR_TOKEN``
in the environment (or ``STONKS_MONITOR_TOKEN_FILE``)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["MONITOR_TOKEN_ENV", "PlatformSettings"]

#: The monitor's bearer token, shared with the monitor and the status page.
MONITOR_TOKEN_ENV = "STONKS_MONITOR_TOKEN"


class PlatformSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: The monitor's address. In a container on the PC this is the host's
    #: loopback through mirrored networking (``STONKS_PLATFORM_MONITOR_URL``).
    monitor_url: str = Field(
        default="http://127.0.0.1:8096", max_length=200, pattern=r"^https?://\S+$"
    )
    #: Each read waits at most this long, so a stuck monitor never holds a
    #: request (P49).
    timeout_seconds: float = Field(default=2.0, gt=0, le=10)
    #: The overview is reused for this long: phones poll it.
    cache_seconds: float = Field(default=10.0, ge=0, le=300)
    #: How far back the overview's sparklines reach.
    spark_hours: float = Field(default=6.0, gt=0, le=168)
