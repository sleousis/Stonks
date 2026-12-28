"""The fee schedule of one crypto route (REQ-LEAD-COIN-1).

A route is an exchange market family (Kraken spot, Bitvavo's euro markets)
or a broker's crypto desk (Interactive Brokers). Its first-tier fees are a
fact about the route, recorded with the page they come from and the day
they were read. Fees fall with monthly volume at most venues. The first
tier is the cautious figure for a small account.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class ExchangeFees(BaseModel):
    """First-tier fees of one crypto route, in the trade's quote currency."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: The key a setting names it by, e.g. ``kraken``.
    name: str = Field(min_length=1)
    label: str = Field(min_length=1)
    #: Fee of an order that adds liquidity (a resting limit order), in bps.
    maker_bps: float = Field(ge=0.0)
    #: Fee of an order that takes liquidity (a market order), in bps.
    taker_bps: float = Field(ge=0.0)
    #: Smallest fee per order, in the quote currency (0 = none).
    minimum: float = Field(default=0.0, ge=0.0)
    #: Largest fee per order as a fraction of the trade value. It wins over
    #: the minimum, as Interactive Brokers' page states. ``None`` = no cap.
    max_fraction: float | None = Field(default=None, gt=0.0)
    #: A route Stonks plans to trade. The highest planned taker fee is the
    #: fee of a crypto test with no exchange chosen.
    planned: bool = True
    #: The official page the figures come from.
    source: str = Field(min_length=1)
    #: The day the figures were read from ``source``.
    checked: date

    def rate_bps(self, liquidity: str) -> float:
        return self.maker_bps if liquidity == "maker" else self.taker_bps

    def fee(self, value: float, liquidity: str) -> float:
        """The fee of one order of ``value`` (non-decreasing in ``value``):
        the rate, at least ``minimum``, at most ``max_fraction`` of the
        value (the cap wins)."""
        value = abs(value)
        if value == 0:
            return 0.0
        fee = value * self.rate_bps(liquidity) / 10_000.0
        fee = max(fee, self.minimum)
        if self.max_fraction is not None:
            fee = min(fee, self.max_fraction * value)
        return fee
