"""``[production.new_strategy_watch]``: the closer watch on a strategy just
after its approval (REQ-STRAT-MON-6)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class NewStrategyWatchSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = True
    #: Trading days after the approval day the watch lasts.
    sessions: int = Field(default=10, ge=1)
    #: The exchange calendar that counts them.
    calendar: str = "XNYS"
