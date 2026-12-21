"""What one plan date buys (REQ-LEAD-MSG-1).

The money of a date (the plan's amount plus what earlier dates carried) is
spent toward the plan's mix by the one allocator of new money,
:func:`~stonks.portfolio.contributions.allocate_contribution`
(REQ-LEAD-BUY-1): it buys only, the tickers furthest below their target
first, never sells, and rounds down to whole shares. This module turns its
answer into the lines of a list:

- A ticker without a price keeps its weight's share of the money for the
  next date, so the others never take more than their share.
- A ticker that buys nothing says why: no price, one share costs more than
  its money, it is already at or above its target, or buying it too would
  cost more than the cost limit.
- What no line spends is carried to the next date.

Fees are left to the order path and the plan page's estimate here, so the
lines spend the money at the last close.

Pure: no state, no lake.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from stonks.portfolio.contributions import allocate_contribution
from stonks.portfolio.lots import LotSettings

__all__ = ["Line", "Sizing", "size_lines"]

LineReason = Literal["no_price", "below_one_share", "above_target", "cost_limit"]

#: Plain words for each reason a line buys nothing.
REASONS: dict[str, str] = {
    "no_price": "there is no price for it in the plan's currency",
    "below_one_share": "one share costs more than the money for it",
    "above_target": "it is already at or above its share of the mix",
    "cost_limit": "buying it too would cost more than the cost limit",
}

#: A plan date buys whole shares: the lists name shares a person can buy
#: at any broker.
_WHOLE = LotSettings().rule("whole_shares")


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
    # A ticker without a price keeps its share of the money carried.
    usable = money * min(1.0, sum(weights[t] for t in priced))
    bought: dict[str, float] = {}
    why: dict[str, LineReason] = {}
    if priced and usable > 0:
        plan = allocate_contribution(
            usable,
            targets={t: weights[t] for t in priced},
            positions={t: q for t, q in holdings.items() if t in priced},
            prices=priced,
            lots=_WHOLE,
        )
        bought = {line.ticker: line.quantity for line in plan.lines}
        why = {s.ticker: s.reason for s in plan.skipped}
    lines: list[Line] = []
    spent = 0.0
    for ticker in weights:
        price = priced.get(ticker)
        if price is None:
            lines.append(Line(ticker, 0.0, 0.0, None, "no_price"))
            continue
        shares = float(bought.get(ticker, 0.0))
        reason: LineReason | None = None
        if shares <= 0:
            shares = 0.0
            reason = why.get(ticker, "above_target")
        spent += shares * price
        lines.append(Line(ticker, shares, _cents(shares * price), price, reason))
    return Sizing(tuple(lines), _cents(max(0.0, money - spent)))
