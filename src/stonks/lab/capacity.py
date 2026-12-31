"""How much money a ranked book can run before its costs double
(REQ-LEAD-RANK-15, P19, P20).

A book's yearly cost, as a share of its money, grows with its size: market
impact rises with the share of each day's volume it trades. The book is
run again through :func:`stonks.lab.vectorized.simulate_portfolio` with the
same weights and the same cost model the backtest uses, only with more
money, until its yearly cost is twice what it paid at the tested amount.
The search multiplies the money by :data:`STEP` until the cost has doubled,
then halves the gap (in log steps) until the two ends are within
``tolerance``. It costs about ten runs of one book.

The answer is ``None`` with a plain note when the cost never doubles up to
``max_cash`` (a cost model with no impact, or a very liquid book), or when
the tested amount paid nothing at all, so there is nothing to double.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass

import pandas as pd

from stonks.backtest.costs import CostModel
from stonks.lab.vectorized import MarketPanel, simulate_portfolio

__all__ = ["Capacity", "cost_doubling_cash", "doubling_cash"]

#: Highest amount the search tries.
MAX_CASH = 1e12
#: The search stops when its two ends differ by less than this share.
TOLERANCE = 0.25
#: Each bracketing step multiplies the money by this.
STEP = 4.0


@dataclass(frozen=True)
class Capacity:
    #: The amount the book was tested with.
    tested_cash: float
    #: Yearly cost at the tested amount, as a share of the mean equity.
    tested_cost: float
    #: The amount at which the yearly cost is twice ``tested_cost``
    #: (``None``: it never doubles, see ``note``).
    doubling_cash: float | None
    #: Plain words for a person.
    note: str
    #: The one currency the names trade in, ``None`` when mixed or unknown.
    currency: str | None = None


def _yearly_cost(
    panel: MarketPanel, weights: pd.DataFrame, cost_model: CostModel | None, cash: float
) -> float:
    run = simulate_portfolio(panel, weights, cost_model=cost_model, cash=cash)
    return float(run.segment(0, len(run.dates) - 1)["cost"])


def cost_doubling_cash(
    panel: MarketPanel,
    weights: pd.DataFrame,
    *,
    cost_model: CostModel | None,
    cash: float,
    max_cash: float = MAX_CASH,
    tolerance: float = TOLERANCE,
) -> Capacity:
    """The amount at which the book of ``weights`` (rows: decision bars of
    ``panel``) pays twice the yearly cost it pays with ``cash`` (module
    doc)."""
    return doubling_cash(
        lambda money: _yearly_cost(panel, weights, cost_model, money),
        cash,
        max_cash=max_cash,
        tolerance=tolerance,
    )


def doubling_cash(
    yearly_cost: Callable[[float], float],
    cash: float,
    *,
    max_cash: float = MAX_CASH,
    tolerance: float = TOLERANCE,
) -> Capacity:
    """The amount at which ``yearly_cost(amount)``, a share of the book, is
    twice what it is at ``cash`` (module doc)."""
    if not (cash > 0 and math.isfinite(cash)):
        raise ValueError("cash must be a positive number")
    if not tolerance > 0:
        raise ValueError("tolerance must be above 0")
    base = yearly_cost(cash)
    if not (math.isfinite(base) and base > 0):
        return Capacity(cash, base, None, "The book paid no costs at the tested amount.")
    target = 2.0 * base
    lo, hi = cash, cash * STEP
    while yearly_cost(hi) < target:
        if hi >= max_cash:
            return Capacity(
                cash,
                base,
                None,
                f"Costs do not double up to {max_cash:,.0f}: the cost model adds little "
                "for size here.",
            )
        lo, hi = hi, min(hi * STEP, max_cash)
    while hi / lo > 1.0 + tolerance:
        mid = math.sqrt(lo * hi)
        if yearly_cost(mid) < target:
            lo = mid
        else:
            hi = mid
    return Capacity(
        cash,
        base,
        hi,
        f"Costs double from {base:.2%} to {target:.2%} a year at about {hi:,.0f}.",
    )
