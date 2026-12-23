"""``[production.sample_check]``: the monthly sampled check of stored
history against a second source (REQ-LEAD-HIST-13)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class SampleCheckSettings(BaseModel):
    """Once a month a random sample of stored prices, splits and dividends
    is compared with a second price source, and a sample of stored
    statement values with the SEC's figures as filed. Both match rates are
    stored and the admins are alerted when one is under its gate. Off by
    default: it asks the second source over the network."""

    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    #: The second price source, any ``--source`` id. ``None`` uses
    #: ``[production.price_check] source`` (Yahoo by default).
    source: str | None = None
    #: The job fires weekly and runs once the last run is this many days old.
    every_days: int = Field(default=28, ge=1, le=366)
    #: Price, split and dividend points drawn per run.
    prices: int = Field(default=300, ge=0, le=5000)
    #: Statement values drawn per run.
    statements: int = Field(default=300, ge=0, le=5000)
    #: Alert below these match rates.
    min_price_rate: float = Field(default=0.99, gt=0, le=1)
    min_statement_rate: float = Field(default=0.97, gt=0, le=1)
