"""The estimated costs and fees of one order, for the order ticket.

Every order ticket, paper included, shows what the order should cost
before it is confirmed (REQ-UX-MONEY-8, P22). The estimate comes from the
same cost model the simulated broker fills through
(:class:`~stonks.execution.brokers.simulated.SimulatedCosts`): the
``[backtest.costs]`` model when it is configured, else the legacy flat
``[production]`` slippage and fee. A real broker's own commission preview
(the what-if) stays a separate line where the broker gives one.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

from stonks.backtest.costs import AssetClassCostModel, Trade
from stonks.core.types import AssetClass

if TYPE_CHECKING:  # pragma: no cover
    from stonks.config import Settings
    from stonks.execution.brokers.simulated import SimulatedCosts

_BPS = 10_000.0


class OrderCostEstimate(BaseModel):
    """What one order should cost, in the currency the order is priced in: the
    instrument's, next to it as ``currency``."""

    spread_and_impact: float = Field(
        description="Money lost to the bid-ask spread and market impact (slippage)."
    )
    fees: float = Field(description="Commissions and fees, in the currency of the order.")
    taxes: float = Field(
        default=0.0, description="Taxes the market takes on the trade, such as UK stamp duty."
    )
    total: float = Field(description="spread_and_impact plus fees plus taxes.")
    model: Literal["cost_model", "flat"] = Field(
        description="cost_model: the [backtest.costs] model; flat: the legacy slippage and fee."
    )


class OrderCostEstimator:
    """Estimates orders through one resolved cost model (built once)."""

    def __init__(self, costs: SimulatedCosts) -> None:
        self._costs = costs
        self._model: AssetClassCostModel | None = (
            costs.model.build() if costs.model is not None else None
        )

    @classmethod
    def from_settings(cls, settings: Settings) -> OrderCostEstimator:
        from stonks.execution.brokers.simulated import SimulatedCosts

        return cls(SimulatedCosts.from_settings(settings))

    def estimate(
        self,
        *,
        side: Literal["buy", "sell"],
        quantity: float,
        price: float | None,
        asset_class: AssetClass = "equity",
        ticker: str = "",
    ) -> OrderCostEstimate | None:
        """The estimate, or ``None`` without a positive size and price."""
        qty = abs(quantity)
        if price is None or not (math.isfinite(qty) and math.isfinite(price)):
            return None
        if qty <= 0 or price <= 0:
            return None
        if self._model is not None:
            cost = self._model.cost(
                Trade(ticker=ticker, side=side, quantity=qty, price=price, asset_class=asset_class)
            )
            slip = abs(cost.fill_price - price) * qty
            return OrderCostEstimate(
                spread_and_impact=slip,
                fees=cost.fee - cost.tax,
                taxes=cost.tax,
                total=slip + cost.fee,
                model="cost_model",
            )
        slip = price * self._costs.slippage_bps / _BPS * qty
        fee = self._costs.fee_per_trade
        return OrderCostEstimate(spread_and_impact=slip, fees=fee, total=slip + fee, model="flat")
