"""Settings of futures research and paper books (REQ-LEAD-FUT-3, -4)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["FuturesSettings"]


class FuturesSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Roll or close a held contract this many sessions before the earlier
    #: of its first notice day and last trade day (REQ-LEAD-FUT-4).
    roll_sessions: int = Field(default=3, ge=3, le=30)
    #: Total full contract value as a share of the book's value. 1.0 means
    #: no leverage, the default (REQ-LEAD-FUT-3).
    max_gross: float = Field(default=1.0, gt=0.0, le=1.0)
    #: The overnight move every position must survive with cash left above
    #: the exchange's margin (REQ-LEAD-FUT-3).
    gap: float = Field(default=0.20, ge=0.20, le=1.0)
    #: Commission per contract per side, in the contract's currency.
    commission: float = Field(default=2.0, ge=0.0)
    #: Ticks lost on each fill (half the spread plus slippage).
    slippage_ticks: float = Field(default=1.0, ge=0.0)
