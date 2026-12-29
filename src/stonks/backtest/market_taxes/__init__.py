"""Taxes a market takes on share trades (REQ-LAB-DATA-21).

A registry beside :data:`~stonks.backtest.commissions.COMMISSIONS`: each
public module of this package defines ``TAX``, one country's
:class:`~stonks.backtest.market_taxes.base.MarketTax` with its dated rates,
its exemptions and the official page behind each. A new country is one new
module, and no list is edited.

The tax follows the company's country, not the exchange or the person. What
decides it for one ticker (:class:`TaxFacts`) is read from the lake once by
:func:`stonks.backtest.tax_facts.with_tax_facts` and travels inside
:class:`MarketTaxSettings`. So a backtest, a paper book and the cost on an
order ticket charge the same, and a stored lab run keeps the facts it used.
"""

from __future__ import annotations

import threading
from datetime import date

from pydantic import BaseModel, ConfigDict, Field

from stonks.backtest.market_taxes.base import MarketTax, TaxFacts, TaxGap, TaxRate
from stonks.core.discovery import DuplicatePluginError, public_modules
from stonks.core.instruments import market_of

__all__ = [
    "MarketTax",
    "MarketTaxSettings",
    "TaxFacts",
    "TaxGap",
    "TaxRate",
    "market_taxes",
]

_lock = threading.Lock()
_registry: dict[str, MarketTax] | None = None


def market_taxes() -> dict[str, MarketTax]:
    """Every known tax by the country of the companies it covers."""
    global _registry
    if _registry is not None:
        return _registry
    with _lock:
        if _registry is None:
            found: dict[str, MarketTax] = {}
            for module in public_modules(__name__):
                tax = getattr(module, "TAX", None)
                if tax is None:
                    continue
                if tax.country in found:
                    raise DuplicatePluginError(
                        f"the market tax of {tax.country} is defined twice ({module.__name__})"
                    )
                found[tax.country] = tax
            _registry = found
    return _registry


class MarketTaxSettings(BaseModel):
    """``[backtest.costs.market_taxes]``: taxes on share trades, by the country of the company."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Tickers that pay none, for exemptions the lake cannot tell (AIM shares).
    exempt: tuple[str, ...] = ()
    #: Per ticker, what decides its tax. Filled from the lake, not by hand.
    facts: dict[str, TaxFacts] = Field(default_factory=dict)
    #: The day of a trade that names none. ``None``: the newest rate.
    on: date | None = None

    @property
    def charges(self) -> bool:
        """Whether any trade could pay a tax."""
        return self.enabled and bool(self.facts)

    def tax_of(self, ticker: str) -> MarketTax | None:
        """The tax that covers ``ticker``'s company, exempt trades included."""
        facts = self.facts.get(ticker) if self.enabled else None
        if facts is None or facts.company_country is None or ticker in self.exempt:
            return None
        return market_taxes().get(facts.company_country)

    def bps(self, ticker: str, side: str, day: date | None = None) -> float:
        """The tax on a trade, in bps of its value."""
        tax = self.tax_of(ticker)
        if tax is None:
            return 0.0
        return tax.bps(side, market_of(ticker), self.facts[ticker], day or self.on)

    def gap(self, ticker: str, side: str, day: date | None = None) -> TaxGap | None:
        """What the lake lacked to tax this trade for certain."""
        facts = self.facts.get(ticker) if self.enabled else None
        if facts is None or ticker in self.exempt:
            return None
        if facts.company_country is None:
            return "company_unknown" if side == "buy" else None
        tax = self.tax_of(ticker)
        if tax is None or self.bps(ticker, side, day) == 0.0:
            return None
        return tax.gap(facts, day or self.on)
