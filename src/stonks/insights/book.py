"""The book insights read: cash plus holdings, each already valued in the
book's base currency, so every sum over them is in one currency.

A holding keeps the broker's own symbol when no ticker maps to it (a synced
account's "not covered" position), so insights can show it without pricing
or scoring it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

Side = Literal["long", "short"]


@dataclass(frozen=True)
class Holding:
    symbol: str
    ticker: str | None
    quantity: float
    #: In :attr:`currency`.
    price: float | None
    #: In the book's base currency. ``None`` without a price, or without an
    #: FX rate for :attr:`currency`.
    market_value: float | None
    asset_class: str | None = None
    sector: str | None = None
    #: The currency it trades in (the major unit: ``GBP``, never pence).
    currency: str | None = None
    #: The same value in :attr:`currency`.
    local_value: float | None = None

    @property
    def side(self) -> Side:
        return "short" if self.quantity < 0 else "long"

    @property
    def priced(self) -> bool:
        return self.market_value is not None


@dataclass(frozen=True)
class Book:
    cash: float
    holdings: tuple[Holding, ...]
    base_currency: str = "USD"

    @property
    def priced(self) -> tuple[Holding, ...]:
        return tuple(h for h in self.holdings if h.priced)

    @property
    def unpriced(self) -> tuple[Holding, ...]:
        """Holdings nobody quotes a price for."""
        return tuple(h for h in self.holdings if not h.priced and h.local_value is None)

    @property
    def unconverted(self) -> tuple[Holding, ...]:
        """Holdings with a value in their own currency only: no FX rate
        gives it in the base currency."""
        return tuple(h for h in self.holdings if not h.priced and h.local_value is not None)

    @property
    def uncovered(self) -> tuple[Holding, ...]:
        """Holdings no ticker maps to."""
        return tuple(h for h in self.holdings if h.ticker is None)

    @property
    def invested(self) -> float:
        return sum(h.market_value or 0.0 for h in self.holdings)

    @property
    def gross_invested(self) -> float:
        return sum(abs(h.market_value or 0.0) for h in self.holdings)

    @property
    def total_value(self) -> float:
        return self.cash + self.invested
