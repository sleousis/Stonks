"""``[records]`` settings: outside timestamps of sealed records
(REQ-LEAD-SEAL-4, decision LEAD12)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

#: Public OpenTimestamps calendars, run by people other than Stonks.
DEFAULT_CALENDARS = [
    "https://a.pool.opentimestamps.org",
    "https://b.pool.opentimestamps.org",
    "https://a.pool.eternitywall.com",
]


class OutsideTimestampSettings(BaseModel):
    """How the ``record_timestamps`` job stamps the newest public entry of
    each record whose owner turned outside timestamps on. Nothing is sent
    for a record with the switch off, and the switch is off for every new
    record."""

    model_config = ConfigDict(extra="forbid")

    #: A registered timestamp service (``stonks.records.stamping``).
    service: str = "opentimestamps"
    #: The calendars the ``opentimestamps`` service tries, in order.
    calendars: list[str] = Field(default_factory=lambda: list(DEFAULT_CALENDARS), min_length=1)
    timeout_seconds: float = Field(default=10.0, gt=0, le=120)
    #: Minutes to wait after a failed try before the next one.
    retry_minutes: int = Field(default=60, ge=1, le=24 * 60)
    #: The newest entry is overdue when it has no stamp this many hours
    #: after it was sealed.
    due_hours: int = Field(default=24, ge=1, le=24 * 7)


class RecordsSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timestamps: OutsideTimestampSettings = Field(default_factory=OutsideTimestampSettings)
