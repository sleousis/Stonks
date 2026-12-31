"""What a plan does: its terms (REQ-LEAD-PLAN-1, REQ-LEAD-PLAN-3).

A plan has an amount in a currency, a cadence (weekly, monthly or
quarterly), a first date, one portfolio and one target. The target is a
fixed mix of tickers with weights that add up to 100%, or one strategy the
portfolio follows.

It acts in one of three ways:

- ``remind``: a list on the due date. The person buys at their own broker
  and marks what they did. Every plan starts here unless told otherwise.
- ``ask``: the plan prepares the date and does nothing until the person
  says yes.
- ``auto``: the plan does the date by itself.

``book`` says where ``ask`` and ``auto`` buy. ``paper``: on a simulated
portfolio, or in the paper account beside a portfolio at a broker.
``broker``: orders at the portfolio's own broker, which the service allows
only after the paper days, at a live stage that sends orders and once the
person's account checks are clear.

The terms are stored as JSON on the plan and on each of its versions.
"""

from __future__ import annotations

import math
import re
from datetime import date
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.plans.schedule import Cadence

__all__ = [
    "DEFAULT_DRIFT_BAND",
    "MAX_TICKERS",
    "Acts",
    "MixTarget",
    "PlanTerms",
    "StrategyTarget",
    "Target",
    "Where",
]

#: The most tickers one mix may hold.
MAX_TICKERS = 20

_TICKER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-_^=]{0,39}$")

#: How far one ticker's share may move from its target before the plan page
#: suggests a full rebalance: 5 percentage points (REQ-LEAD-BUY-6).
DEFAULT_DRIFT_BAND = 0.05

Acts = Literal["remind", "ask", "auto"]
#: Where a plan that acts buys.
Where = Literal["paper", "broker"]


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
    acts: Acts = Field(
        default="remind",
        description="remind: you get a list on the due date and buy at your own broker. ask: "
        "the plan prepares the date and waits for your yes. auto: the plan does it by itself.",
    )
    book: Where = Field(
        default="paper",
        description="Where ask and auto buy. paper: a simulated portfolio, or the paper account "
        "beside a portfolio at a broker. broker: orders at the portfolio's broker, after the "
        "paper days, the live stages and your account checks.",
    )
    drift_band: float = Field(
        default=DEFAULT_DRIFT_BAND,
        gt=0,
        le=1,
        description="How far one ticker may move from its share of the mix, as a fraction (0.05 "
        "is 5 percentage points), before the plan page suggests a full rebalance. A plan never "
        "sells by itself.",
    )

    broker_plan: bool = Field(
        default=False,
        description="The broker's own recurring plan does the buying, set up there by hand. "
        "Stonks lists what it should buy, matches the synced buys to the list and never sends an "
        "order. Only for remind and a fixed mix.",
    )

    @field_validator("name")
    @classmethod
    def _name(cls, value: str | None) -> str | None:
        return (value or "").strip() or None

    @model_validator(mode="after")
    def _finite(self) -> PlanTerms:
        if not math.isfinite(self.amount):
            raise ValueError("the amount must be a number")
        if self.broker_plan and (self.acts != "remind" or self.target.kind != "mix"):
            raise ValueError(
                "your broker's own plan does the buying, so this plan can only list a fixed mix"
            )
        if self.book == "broker":
            if self.acts == "remind":
                raise ValueError("a plan that only reminds you sends no orders to a broker")
            if self.target.kind != "mix":
                raise ValueError(
                    "the money for a strategy at your broker comes from your own standing"
                    " order, so this plan can only remind you"
                )
        return self

    @property
    def tickers(self) -> list[str]:
        return list(self.target.weights) if isinstance(self.target, MixTarget) else []

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, text: str) -> PlanTerms:
        return cls.model_validate_json(text)
