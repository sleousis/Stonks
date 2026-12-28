"""What a plan does: its terms (REQ-LEAD-PLAN-1).

A plan has an amount in a currency, a cadence (weekly, monthly or
quarterly), a first date, one portfolio and one target. The target is a
fixed mix of tickers with weights that add up to 100%, or one strategy the
portfolio follows. A plan runs on a simulated portfolio (it records the
deposit and places the buys there) or as reminders only (the person buys
at their own broker and marks what they did).

The terms are stored as JSON on the plan and on each of its versions.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.plans.schedule import Cadence

__all__ = ["MAX_TICKERS", "MixTarget", "PlanTerms", "RunsAs", "StrategyTarget", "Target"]

#: The most tickers one mix may hold.
MAX_TICKERS = 20

_TICKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_^=]{0,39}$")

RunsAs = Literal["simulated", "remind"]


class MixTarget(BaseModel):
    """A fixed mix: each ticker's share of the plan, adding up to 100%."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["mix"] = "mix"
    weights: dict[str, float] = Field(
        description="Ticker to its share of the plan, as a fraction (0.6 is 60%). The shares "
        "add up to 1."
    )

    @field_validator("weights")
    @classmethod
    def _weights(cls, value: dict[str, float]) -> dict[str, float]:
        if not value:
            raise ValueError("a mix needs at least one ticker")
        if len(value) > MAX_TICKERS:
            raise ValueError(f"a mix holds at most {MAX_TICKERS} tickers")
        out: dict[str, float] = {}
        for ticker, weight in value.items():
            name = ticker.strip().upper()
            if not _TICKER.match(name):
                raise ValueError(f"{ticker!r} is not an instrument id")
            if name in out:
                raise ValueError(f"{name} is in the mix twice")
            if not (math.isfinite(weight) and 0 < weight <= 1):
                raise ValueError(f"the share of {name} must be above 0% and at most 100%")
            out[name] = float(weight)
        if abs(sum(out.values()) - 1.0) > 1e-4:
            raise ValueError("the shares of a mix must add up to 100%")
        return out


class StrategyTarget(BaseModel):
    """One strategy the portfolio follows: the plan only adds money for it
    to invest (REQ-LEAD-PLAN-9)."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["strategy"] = "strategy"
    strategy_id: str = Field(min_length=1, max_length=64)


Target = Annotated[MixTarget | StrategyTarget, Field(discriminator="kind")]


class PlanTerms(BaseModel):
    """Everything a plan does on a due date."""

    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, max_length=80)
    amount: float = Field(gt=0, le=1e9, description="The money of each due date.")
    currency: str = Field(pattern=r"^[A-Z]{3}$", description="The currency of amount.")
    cadence: Cadence
    first_date: date = Field(description="The first due date. Later dates keep its day.")
    target: Target
    runs_as: RunsAs = Field(
        default="remind",
        description="simulated: the plan deposits and buys on a simulated portfolio. remind: "
        "you get a list on the due date and buy at your own broker.",
    )

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _finite(self) -> PlanTerms:
        if not math.isfinite(self.amount):
            raise ValueError("the amount must be a number")
        return self

    @property
    def tickers(self) -> list[str]:
        return list(self.target.weights) if isinstance(self.target, MixTarget) else []

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, text: str) -> PlanTerms:
        return cls.model_validate_json(text)
