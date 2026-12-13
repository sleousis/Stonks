"""``[slo]``: the written service level targets (docs/slo.md).

The defaults are the owner's (decision OPS5, 2026-12-06), measured on the
home PC. A target warns. It never blocks a release or a trade.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["SloSettings"]


class SloSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Off: no probe, no weekly report, no warning. The view still reads.
    enabled: bool = True
    #: Days the shown result covers.
    window_days: int = Field(default=28, ge=7, le=92)
    #: The exchange calendar whose sessions are "market hours".
    calendar: str = Field(default="XNYS", min_length=1, max_length=20)
    #: Share of sessions whose trading run finished by its deadline.
    tick_objective: float = Field(default=0.99, gt=0, lt=1)
    #: Share of sessions whose price update finished by its deadline.
    ingest_objective: float = Field(default=0.99, gt=0, lt=1)
    #: Share of market-hour minutes in which the API answered.
    availability_objective: float = Field(default=0.995, gt=0, lt=1)
    #: Share of alerts handed to their channel in time ...
    alert_objective: float = Field(default=0.99, gt=0, lt=1)
    #: ... which is within this many minutes.
    alert_minutes: float = Field(default=5.0, gt=0, le=1440)
    #: How long the probe waits for the API before it counts as down.
    probe_timeout_seconds: float = Field(default=5.0, gt=0, le=30)
    #: The API's base URL. Empty: ``STONKS_API_URL``, else this machine's
    #: own ``stonks serve``.
    probe_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://\S+$")
