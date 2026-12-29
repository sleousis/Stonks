"""The configured costs with the market taxes of the tickers at hand.

Everything the app shows about the cost of an order goes through here, so it
charges the same taxes as a backtest and a paper fill (P21).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from datetime import date
from typing import TYPE_CHECKING

from stonks.backtest.costs import CostModelSettings
from stonks.backtest.tax_facts import with_tax_facts
from stonks.execution.brokers.simulated import SimulatedCosts
from stonks.execution.cost_estimate import OrderCostEstimator
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.app.context import AppContext

__all__ = ["order_costs", "taxed_costs"]

_log = get_logger("stonks.app.order_costs")


def taxed_costs(
    ctx: AppContext, costs: CostModelSettings, tickers: Iterable[str], day: date
) -> CostModelSettings:
    """``costs`` with the tax facts of ``tickers`` on ``day``. An estimate
    never fails a page: with no lake to read it leaves the taxes out."""
    names = [t for t in tickers if t]
    if not costs.market_taxes.enabled or not names:
        return costs
    try:
        with ctx.lake() as lake:
            return with_tax_facts(costs, lake, names, end=day)
    except Exception as exc:
        _log.warning("order_costs.taxes_unread", error=str(exc), error_type=type(exc).__name__)
        return costs


def order_costs(ctx: AppContext, tickers: Iterable[str], day: date) -> OrderCostEstimator:
    """The estimator for orders in ``tickers`` on ``day``."""
    costs = SimulatedCosts.from_settings(ctx.settings)
    if costs.model is None:
        return OrderCostEstimator(costs)
    return OrderCostEstimator(replace(costs, model=taxed_costs(ctx, costs.model, tickers, day)))
