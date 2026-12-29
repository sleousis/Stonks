"""What the trades of a backtest cost, and which fee rules priced them.

``TradeStats.costs_paid`` is one number. A person who picks "IBKR tiered
fees" also needs to see that those fees were charged, so :func:`costs_paid`
names where the rules came from (:class:`CostRules`), the broker schedules
that priced a trade, and splits the money into fees and into what the spread
and the price impact took.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.trades import fill_slippage
from stonks.core.types import AssetClass

__all__ = ["CostRules", "CostSource", "CostsPaid", "costs_paid"]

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

    @property
    def total(self) -> float:
        return self.fees + self.spread_and_impact


def costs_paid(broker: SimulatedBroker, rules: CostRules, *, start: float) -> CostsPaid:
    """What ``broker``'s fills cost under ``rules``, for a book that started
    with ``start`` in cash."""
    fills = broker.fills
    fees = float(sum(f.fee for f in fills))
    adverse = float(sum(fill_slippage(f, broker.reference_price) for f in fills))
    schedules: set[str] = set()
    if rules.settings is not None:
        traded: set[AssetClass] = {broker.asset_class(f.ticker) for f in fills}
        schedules = {rules.settings.for_asset_class(c).commission for c in traded} - {"none"}
    return CostsPaid(
        source=rules.source,
        preset=rules.preset,
        schedules=tuple(sorted(schedules)),
        fees=fees,
        spread_and_impact=adverse,
        share_of_start=(fees + adverse) / start if start > 0 else 0.0,
    )
