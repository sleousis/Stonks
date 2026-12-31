"""What the trades of a backtest cost, and which fee rules priced them.

``TradeStats.costs_paid`` is one number. A person who picks "IBKR tiered
fees" also needs to see that those fees were charged, so :func:`costs_paid`
names where the rules came from (:class:`CostRules`), the broker schedules
that priced a trade, and splits the money into fees, the taxes markets took,
what changing currency took and what the spread and the price impact took.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.market_taxes import MarketTax, TaxGap, TaxRate, market_taxes
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.trades import fill_slippage
from stonks.core.types import AssetClass

__all__ = ["CostRules", "CostSource", "CostsPaid", "TaxPaid", "costs_paid"]

#: ``configured``: the ``[backtest.costs]`` an admin set. ``preset``: a named
#: cost model. ``flat``: a flat slippage and fee per trade. ``custom``: cost
#: settings sent with the request.
CostSource = Literal["configured", "preset", "flat", "custom"]


@dataclass(frozen=True)
class CostRules:
    """The rules a backtest charges its trades by."""

    source: CostSource
    #: The cost model's settings; ``None`` for a flat slippage and fee.
    settings: CostModelSettings | None
    #: The preset's name when ``source`` is ``preset``.
    preset: str | None = None


@dataclass(frozen=True)
class TaxPaid:
    """One market's tax over the whole test."""

    tax: MarketTax
    amount: float
    #: The rates that were charged, oldest first.
    rates: tuple[TaxRate, ...]


@dataclass(frozen=True)
class CostsPaid:
    source: CostSource
    preset: str | None
    #: Broker fee schedules that priced at least one trade, by name.
    schedules: tuple[str, ...]
    #: Commissions, percentage fees and regulatory fees, in cash.
    fees: float
    #: What the spread and the price impact took, in cash.
    spread_and_impact: float
    #: ``total`` over the starting cash.
    share_of_start: float
    #: What each market took as tax, largest first. Not part of ``fees``.
    taxes: tuple[TaxPaid, ...] = ()
    #: Traded tickers whose tax rests on something the lake lacks.
    tax_gaps: tuple[tuple[str, TaxGap], ...] = ()
    #: What changing currency took, in cash. Not part of ``fees``.
    conversion: float = 0.0

    @property
    def tax(self) -> float:
        return sum(t.amount for t in self.taxes)

    @property
    def total(self) -> float:
        return self.fees + self.tax + self.conversion + self.spread_and_impact


def costs_paid(broker: SimulatedBroker, rules: CostRules, *, start: float) -> CostsPaid:
    """What ``broker``'s fills cost under ``rules``, for a book that started
    with ``start`` in cash."""
    fills = broker.fills
    charged = float(sum(f.fee for f in fills))
    adverse = float(sum(fill_slippage(f, broker.reference_price) for f in fills))
    schedules: set[str] = set()
    if rules.settings is not None:
        traded: set[AssetClass] = {broker.asset_class(f.ticker) for f in fills}
        schedules = {rules.settings.for_asset_class(c).commission for c in traded} - {"none"}
    taxes, gaps = _taxes_paid(broker, rules.settings)
    conversion = float(sum(broker.conversion_paid(f.order_client_id) for f in fills))
    return CostsPaid(
        source=rules.source,
        preset=rules.preset,
        schedules=tuple(sorted(schedules)),
        fees=charged - sum(t.amount for t in taxes) - conversion,
        spread_and_impact=adverse,
        share_of_start=(charged + adverse) / start if start > 0 else 0.0,
        taxes=taxes,
        tax_gaps=gaps,
        conversion=conversion,
    )


def _taxes_paid(
    broker: SimulatedBroker, settings: CostModelSettings | None
) -> tuple[tuple[TaxPaid, ...], tuple[tuple[str, TaxGap], ...]]:
    if settings is None or not settings.market_taxes.charges:
        return (), ()
    rules = settings.market_taxes
    amounts: dict[str, float] = {}
    rates: dict[str, set[TaxRate]] = {}
    gaps: dict[tuple[str, TaxGap], None] = {}
    for fill in broker.fills:
        day = fill.filled_at.date()
        gap = rules.gap(fill.ticker, fill.side, day)
        if gap is not None:
            gaps[(fill.ticker, gap)] = None
        paid = broker.tax_paid(fill.order_client_id)
        tax = rules.tax_of(fill.ticker)
        rate = tax.rate_on(day) if tax is not None else None
        if paid and tax is not None and rate is not None:
            amounts[tax.country] = amounts.get(tax.country, 0.0) + paid
            rates.setdefault(tax.country, set()).add(rate)
    known = market_taxes()
    paid_by_market = [
        TaxPaid(tax=known[c], amount=a, rates=tuple(sorted(rates[c], key=lambda r: r.since)))
        for c, a in amounts.items()
    ]
    return tuple(sorted(paid_by_market, key=lambda t: -t.amount)), tuple(sorted(gaps))
