"""What one plan date buys (REQ-LEAD-MSG-1).

The money of a date (the plan's amount plus what earlier dates carried) is
split toward the plan's mix, given what the plan already holds:

1. The target of each ticker is its weight of the plan's value after the
   money arrives. A ticker below its target gets money to close the gap, a
   ticker at or above it gets none. Nothing is ever sold.
2. When the gaps need more than the money, each gets the same share of
   its gap. When they need less, the rest is spread by the weights.
3. Shares are whole, rounded down. The money a ticker could not use, a
   ticker without a price and one share dearer than its money are carried
   to the next date, each with a reason. A ticker without a price keeps
   its weight's share of the money for the next date.

This is the first slice of the plan's buying. Fractions, fees and the
cost limit come with REQ-LEAD-BUY-1 to -4 and REQ-LEAD-COST-2.

Pure: no state, no lake.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

__all__ = ["Line", "Sizing", "size_lines"]

LineReason = Literal["no_price", "below_one_share", "above_target"]

#: Plain words for each reason a line buys nothing.
REASONS: dict[str, str] = {
    "no_price": "there is no price for it in the plan's currency",
    "below_one_share": "one share costs more than the money for it",
    "above_target": "it is already at or above its share of the mix",
}


@dataclass(frozen=True)
class Line:
    ticker: str
    #: Whole shares to buy (about, since the price moves).
    shares: float
    #: The money the split gives this ticker.
    money: float
    #: The price the shares were worked out at, or ``None`` without one.
    price: float | None
    #: Why the line buys nothing, or ``None`` when it buys.
    reason: LineReason | None = None


@dataclass(frozen=True)
class Sizing:
    lines: tuple[Line, ...]
    #: The money no line spends: carried to the next date.
    leftover: float


def _cents(value: float) -> float:
    return round(value + 0.0, 2)


def size_lines(
    money: float,
    weights: Mapping[str, float],
    prices: Mapping[str, float],
    holdings: Mapping[str, float],
) -> Sizing:
    """Split ``money`` over ``weights`` (see the module doc)."""
    if not math.isfinite(money) or money < 0:
        raise ValueError("the money of a date is a finite amount, never negative")
    priced = {t: p for t, p in prices.items() if t in weights and math.isfinite(p) and p > 0}
    value = sum(holdings.get(t, 0.0) * p for t, p in priced.items())
    total = value + money
    gaps = {t: max(0.0, weights[t] * total - holdings.get(t, 0.0) * p) for t, p in priced.items()}
    # A ticker without a price keeps its share of the money carried.
    usable = money * min(1.0, sum(weights[t] for t in priced))
    need = sum(gaps.values())
    if need > usable and need > 0:
        alloc = {t: gap * usable / need for t, gap in gaps.items()}
    else:
        spare = usable - need
        weight_priced = sum(weights[t] for t in priced) or 1.0
        alloc = {t: gaps[t] + spare * weights[t] / weight_priced for t in priced}
    lines: list[Line] = []
    spent = 0.0
    for ticker in weights:
        price = priced.get(ticker)
        if price is None:
            lines.append(Line(ticker, 0.0, 0.0, None, "no_price"))
            continue
        share = alloc.get(ticker, 0.0)
        shares = float(math.floor(share / price + 1e-9))
        if shares * price > share + 1e-9:
            shares = max(0.0, shares - 1)
        reason: LineReason | None = None
        if shares == 0:
            reason = "above_target" if share <= 1e-9 else "below_one_share"
        spent += shares * price
        lines.append(Line(ticker, shares, _cents(share), price, reason))
    return Sizing(tuple(lines), _cents(max(0.0, money - spent)))
