"""What one plan date buys (REQ-LEAD-MSG-1, REQ-LEAD-PLAN-11).

The money of a date (the plan's amount plus what earlier dates carried) is
spent toward the plan's mix by the one allocator of new money,
:func:`~stonks.portfolio.contributions.allocate_contribution`
(REQ-LEAD-BUY-1): it buys only, the tickers furthest below their target
first, never sells, and rounds down to what the book can trade. This
module turns its answer into the lines of a list:

- A ticker the plan cannot buy now (it has no price, or the plan stopped
  buying it) keeps its share of the date's amount, line by line
  (``held_back``). What earlier dates kept for it stays kept too
  (``reserved``), so the others never get its share. Once it can be bought
  again, the money kept for it is spent like any other.
- A ticker that buys nothing says why: no price, stopped, one share costs
  more than its money, it is already at or above its target, or buying it
  too would cost more than the cost limit.
- What no line spends is carried to the next date.

:func:`dates_to_first_share` answers how long a plan must save before it
can buy one share of a ticker, by running the same allocator date after
date (REQ-LEAD-BUY-5).

Pure: no state, no lake.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from typing import Literal

from stonks.backtest.costs import CostModel
from stonks.portfolio.contributions import DEFAULT_MAX_COST_SHARE, allocate_contribution
from stonks.portfolio.lots import LotRule, LotSettings

__all__ = [
    "BuyRules",
    "Line",
    "Sizing",
    "dates_to_first_share",
    "size_lines",
]

LineReason = Literal["no_price", "stopped", "below_one_share", "above_target", "cost_limit"]

#: Plain words for each reason a line buys nothing.
REASONS: dict[str, str] = {
    "no_price": "there is no price for it in the plan's currency",
    "stopped": "the plan stopped buying it, and its money is kept",
    "below_one_share": "one share costs more than the money for it",
    "above_target": "it is already at or above its share of the mix",
    "cost_limit": "buying it too would cost more than the cost limit",
}

#: A plan date buys whole shares unless the book says it takes fractions:
#: the lists name shares a person can buy at any broker.
_WHOLE = LotSettings().rule("whole_shares")
#: The longest saving :func:`dates_to_first_share` works out.
MAX_SAVING_DATES = 600


@dataclass(frozen=True)
class BuyRules:
    """How the plan's book trades: its lots, its costs and the cost limit."""

    lots: LotRule | None = None
    cost_model: CostModel | None = None
    asset_classes: Mapping[str, str] = field(default_factory=dict[str, str])
    max_cost_share: float = DEFAULT_MAX_COST_SHARE


@dataclass(frozen=True)
class Line:
    ticker: str
    #: Shares to buy (about, since the price moves).
    shares: float
    #: The money the split gives this ticker, expected fees included.
    money: float
    #: The price the shares were worked out at, or ``None`` without one.
    price: float | None
    #: Why the line buys nothing, or ``None`` when it buys.
    reason: LineReason | None = None
    #: The part of the date's amount kept for a ticker it cannot buy.
    held_back: float = 0.0
    #: The part of ``money`` that is the expected fee.
    fee: float = 0.0
    #: The expected fill price (the price plus the cost model's slippage).
    fill_price: float | None = None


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
    *,
    amount: float | None = None,
    stopped: Collection[str] = (),
    reserved: Mapping[str, float] | None = None,
    rules: BuyRules | None = None,
) -> Sizing:
    """Split ``money`` over ``weights`` (see the module doc). ``amount`` is
    the date's own part of ``money`` (all of it when ``None``)."""
    if not math.isfinite(money) or money < 0:
        raise ValueError("the money of a date is a finite amount, never negative")
    rules = rules or BuyRules()
    fresh = min(money, money if amount is None else amount)
    kept = dict(reserved or {})
    buys = {
        t: p
        for t, p in prices.items()
        if t in weights and t not in stopped and math.isfinite(p) and p > 0
    }
    blocked = [t for t in weights if t not in buys]
    held_back = {t: _cents(fresh * weights[t]) for t in blocked}
    usable = money - sum(held_back.values()) - sum(max(kept.get(t, 0.0), 0.0) for t in blocked)
    bought: dict[str, tuple[float, float, float]] = {}
    why: dict[str, LineReason] = {}
    if buys and usable > 0:
        # among the tickers that can be bought, the mix keeps its proportions
        total = sum(weights[t] for t in buys)
        plan = allocate_contribution(
            usable,
            targets={t: weights[t] / total for t in buys},
            positions={t: q for t, q in holdings.items() if t in buys},
            prices=buys,
            lots=rules.lots or _WHOLE,
            asset_classes=rules.asset_classes,
            cost_model=rules.cost_model,
            max_cost_share=rules.max_cost_share,
        )
        bought = {ln.ticker: (ln.quantity, ln.fill_price, ln.fee) for ln in plan.lines}
        why = {s.ticker: s.reason for s in plan.skipped}
    lines: list[Line] = []
    spent = 0.0
    for ticker in weights:
        if ticker in held_back:
            reason: LineReason = "stopped" if ticker in stopped else "no_price"
            lines.append(Line(ticker, 0.0, 0.0, None, reason, held_back[ticker]))
            continue
        shares, fill, fee = bought.get(ticker, (0.0, 0.0, 0.0))
        cost = shares * fill + fee
        spent += cost
        lines.append(
            Line(
                ticker,
                shares,
                _cents(cost),
                buys[ticker],
                None if shares > 0 else why.get(ticker, "above_target"),
                fee=fee,
                fill_price=fill if shares > 0 else None,
            )
        )
    return Sizing(tuple(lines), _cents(max(0.0, money - spent)))


def dates_to_first_share(
    amount: float,
    weights: Mapping[str, float],
    prices: Mapping[str, float],
    *,
    carried: float = 0.0,
    holdings: Mapping[str, float] | None = None,
    rules: BuyRules | None = None,
) -> dict[str, int]:
    """For each ticker whose one share costs more than ``amount``: about how
    many dates of saving until the plan buys its first one, at today's
    prices. A ticker it would not reach within :data:`MAX_SAVING_DATES` has
    that many. Empty when every share costs no more than the amount."""
    held = dict(holdings or {})
    dear = {
        t for t, p in prices.items() if t in weights and math.isfinite(p) and p > amount > 0
    } - {t for t, q in held.items() if q > 0}
    out: dict[str, int] = {}
    carry = max(carried, 0.0)
    for step in range(1, MAX_SAVING_DATES + 1):
        if not dear - out.keys():
            break
        sizing = size_lines(amount + carry, weights, prices, held, amount=amount, rules=rules)
        for line in sizing.lines:
            if line.shares > 0:
                held[line.ticker] = held.get(line.ticker, 0.0) + line.shares
                if line.ticker in dear:
                    out.setdefault(line.ticker, step)
        carry = sizing.leftover
    return {t: out.get(t, MAX_SAVING_DATES) for t in sorted(dear)}
