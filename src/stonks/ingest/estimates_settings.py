"""``[ingest.estimates]``: the weekly refresh of analyst estimates
(REQ-LEAD-HIST-6, :mod:`stonks.ingest.estimates_refresh`)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["EstimatesRefreshSettings"]


class EstimatesRefreshSettings(BaseModel):
    """``[ingest.estimates]``: the weekly refresh of analyst estimates."""

    model_config = ConfigDict(extra="forbid")

    #: Refresh a name once its last refresh is this many days old.
    every_days: int = Field(default=7, ge=1, le=31)
    #: The most vendor calls one day's run may use.
    max_calls_per_day: int = Field(default=2_000, ge=0)
    #: Vendor calls one ticker's estimates cost (EODHD fundamentals: 10).
    calls_per_ticker: int = Field(default=10, ge=1)
    #: The share of the account's daily limit the run always leaves free
    #: for other work (prices, the backfill, people's own requests).
    keep_free_share: float = Field(default=0.2, ge=0, lt=1)
