"""Where a backtest or a lab run spent its time, for the API
(REQ-LEAD-SPEED-6)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from stonks.core.timing import TimePart, TimeSplit


class TimingView(BaseModel):
    """Seconds of work per part. A run on several worker processes adds
    their seconds up, so the total can be longer than the run took."""

    reading: float = Field(description="Seconds reading prices and other data.")
    scoring: float = Field(description="Seconds the strategy took to score its names.")
    orders: float = Field(description="Seconds turning scores into orders, risk rules included.")
    filling: float = Field(description="Seconds filling orders.")
    reporting: float = Field(description="Seconds computing the figures of the result.")
    other: float = Field(description="Seconds in no part above, such as fitting a model.")
    total: float
    slowest: TimePart | None = Field(
        default=None, description="The part that took longest, null when nothing was timed."
    )

    @classmethod
    def of(cls, split: TimeSplit | None) -> TimingView | None:
        if split is None:
            return None
        return cls(**split.to_dict(), total=round(split.total, 3), slowest=split.slowest)
