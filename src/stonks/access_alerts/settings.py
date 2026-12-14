"""``[access_alerts]``: when a spike at the door alerts the admins."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["AccessAlertsSettings"]


class AccessAlertsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: How often the app looks. Capped so an alert is never 5 minutes late.
    check_seconds: int = Field(default=60, ge=5, le=240)
    #: The stretch of time counted.
    window_minutes: int = Field(default=5, ge=1, le=60)
    #: A window is a spike at this many of each, or at ``factor`` times the
    #: last day's usual count, whichever is higher.
    min_signups: int = Field(default=10, ge=1)
    min_failed_signins: int = Field(default=20, ge=1)
    min_rate_limited: int = Field(default=100, ge=1)
    factor: float = Field(default=4.0, ge=1)
    #: A spike that lasts is told again after this long.
    repeat_minutes: int = Field(default=60, ge=5)
