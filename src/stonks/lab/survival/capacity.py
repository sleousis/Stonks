"""The money at which a ranking strategy's costs double (REQ-LEAD-RANK-15,
P19, P20).

One backtest keeps every trade as the cost model saw it: price, size, bar
volume, average volume and volatility. The same trades are then priced
again at larger sizes with the same model, until the yearly cost, as a
share of the money, is twice what the tested amount paid
(:func:`stonks.lab.capacity.doubling_cash`). No second backtest runs, so
this is as cheap for 5,000 names as for ten.

The answer keeps the trades fixed. A cap on the share of volume an order
may take (``[backtest.execution]``) would leave part of a larger book
unfilled, which this does not count.

The runner adds the test to every run of a strategy that ranks its whole
universe. It is for information and never fails a run.
"""

from __future__ import annotations

import dataclasses
import math
from collections.abc import Sequence
from typing import Any, ClassVar, Literal

from stonks.backtest.costs import CostModel, Trade, TradeCost
from stonks.backtest.fill_settings import MarketStatsSpec
from stonks.core.protocols import Strategy, SurvivalReport
from stonks.lab.backtesting import LAB_INITIAL_CASH, run_backtest_with_fills
from stonks.lab.capacity import doubling_cash

__all__ = ["CapacityTest", "RecordedCosts", "trades_cost"]

_WINDOWS = ("val", "full")


class RecordedCosts:
    """The dataset's cost settings, with every trade they priced kept."""

    def __init__(self, settings: Any) -> None:
        self._settings = settings
        self.model: CostModel | None = None
        self.priced: list[tuple[Trade, TradeCost]] = []

    @property
    def market_stats_spec(self) -> MarketStatsSpec | None:
        """The lagged volume and volatility the model prices with: the
        engine reads them only when it is asked to."""
        return getattr(self.model, "market_stats_spec", None)

    def build(self) -> RecordedCosts:
        self.model = self._settings.build()
        return self

    def cost(self, trade: Trade) -> TradeCost:
        assert self.model is not None
        out = self.model.cost(trade)
        self.priced.append((trade, out))
        return out

    def filled(self, fills: Sequence[Any]) -> list[Trade]:
        """The trades behind ``fills``: a broker may price an order more
        than once before it settles on a size. A fill is in the book's
        currency, a trade in the share's own (REQ-LAB-DATA-15)."""
        by_fill = {
            (t.ticker, t.side, t.quantity, c.fill_price * _rate(t)): t for t, c in self.priced
        }
        found = (by_fill.get((f.ticker, f.side, f.quantity, f.price)) for f in fills)
        return [t for t in found if t is not None]


def _rate(trade: Trade) -> float:
    """Units of the book's currency per unit of the trade's."""
    return 1.0 if trade.fx_rate is None else trade.fx_rate


def trades_cost(model: CostModel, trades: Sequence[Trade], times: float) -> float:
    """What ``trades`` cost in the book's cash at ``times`` their size, divided by
    ``times``: comparable with the cost at the tested size."""
    total = 0.0
    for trade in trades:
        big = dataclasses.replace(trade, quantity=trade.quantity * times)
        cost = model.cost(big)
        total += (cost.fee + abs(cost.fill_price - big.price) * big.quantity) * _rate(big)
    return total / times


class CapacityTest:
    id = "capacity"

    option_help: ClassVar[dict[str, str]] = {
        "window": "Which data to test on: val is the held-out window, full is all of it.",
    }

    def __init__(self, window: Literal["val", "full"] = "val") -> None:
        if window not in _WINDOWS:
            raise ValueError(f"window must be one of {_WINDOWS}, got {window!r}")
        self._window = window

    def run(self, strategy: Strategy, context: Any) -> SurvivalReport:
        settings = getattr(context, "costs", None)
        if settings is None:
            return SurvivalReport(self.id, True, {}, "n/a: the run charges no costs")
        window = context.val_window if self._window == "val" else context.full_window
        costs = RecordedCosts(settings)
        report, fills = run_backtest_with_fills(
            strategy, dataclasses.replace(context, costs=costs), window, benchmark=None
        )
        trades = costs.filled(fills)
        stats = report.trade_stats
        if not trades or costs.model is None or stats is None or not stats.costs_paid:
            return SurvivalReport(self.id, True, {}, "n/a: the strategy paid no costs")
        model = costs.model
        # cash paid to yearly share of the book, as the trade figures count it
        share = float(stats.cost_drag_annual) / float(stats.costs_paid)
        found = doubling_cash(
            lambda cash: share * trades_cost(model, trades, cash / LAB_INITIAL_CASH),
            LAB_INITIAL_CASH,
        )
        metrics = {
            "tested_cash": found.tested_cash,
            "tested_cost": found.tested_cost,
            "doubling_cash": found.doubling_cash if found.doubling_cash else math.nan,
        }
        return SurvivalReport(self.id, True, metrics, found.note)
