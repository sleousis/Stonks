"""New money into a fixed mix, and the money a plan carries (REQ-LEAD-BUY-1,
REQ-LEAD-BUY-2, REQ-LEAD-BUY-4, REQ-LEAD-COST-2, P23).

A plan puts a set amount into a portfolio on a schedule. On each date the
amount, plus what the last date carried, is spent by
:func:`allocate_contribution`:

1. **Buys only.** The mix is reached with new money. Nothing is sold, so a
   date never realises a gain or pays a sale's costs. A full rebalance is
   the planner's job (:mod:`stonks.portfolio.planner`), never a plan's.
2. **Furthest below target first.** The target of each ticker is its weight
   of the book's value after the money arrives. The money first goes to the
   ticker furthest below its target, until it is as close as the next one,
   then to both, and so on (water filling). With more money than all the
   gaps, the rest is spread evenly over them.
3. **No smallest-change rule.** The pipeline skips a trade below
   ``min_trade_weight`` of the book (0.5%). Money a plan added is not held
   back by it: 200 into a 50,000 book is invested (REQ-LEAD-BUY-2).
4. **The trader's cost limit.** When buying every ticker below target
   would cost more than ``max_cost_share`` of the money (1% by default),
   fewer tickers are bought, furthest below target first, until the fees
   fit. When even one order costs more, everything is carried
   (REQ-LEAD-COST-2).
5. **Whole shares carry the rest.** Quantities are rounded down to what the
   broker takes (:class:`~stonks.portfolio.lots.LotRule`). What is left
   buys further shares of the tickers still below target while it can, and
   the rest is carried to the next date with a reason (REQ-LEAD-BUY-4).
6. **Never further from the target than cash.** If the buys would leave
   the book further from its target than keeping the money in cash (a
   large fee on a tiny book), nothing is bought. A property test checks
   this over random books.

:class:`PlanLedger` keeps a plan's money to the cent: deposited, invested,
fees and carried, with ``deposited == invested + fees + carried`` after
every date.

Everything here is pure: no lake, no state, no broker.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from stonks.backtest.costs import CostModel, Trade
from stonks.core.types import Order
from stonks.execution.orders import make_client_id
from stonks.portfolio.lots import LotRule

__all__ = [
    "ContributionLine",
    "ContributionPlan",
    "LedgerEntry",
    "LedgerTotals",
    "PlanLedger",
    "SkipReason",
    "Skipped",
    "allocate_contribution",
    "distance_to_target",
    "standing_order_day",
    "water_fill",
]

_EPS = 1e-9
#: A bound on every sizing loop, so a strange fee model can never stall a plan.
_MAX_STEPS = 10_000
#: The default cost limit: fees at most 1% of the money of a date.
DEFAULT_MAX_COST_SHARE = 0.01

SkipReason = Literal["no_price", "below_one_share", "cost_limit"]

#: Plain words for each reason money was not spent on a ticker.
REASONS: dict[str, str] = {
    "no_price": "there is no recent price for it",
    "below_one_share": "one share costs more than the money for it",
    "cost_limit": "buying it too would cost more than your cost limit",
    "on_target": "the mix is already at its targets",
    "not_closer": "buying would not bring the mix closer to its targets",
}


@dataclass(frozen=True)
class ContributionLine:
    """One buy of a date."""

    ticker: str
    quantity: float
    #: The last price the plan sized with.
    price: float
    #: The expected fill price (the price plus the cost model's slippage).
    fill_price: float
    fee: float

    @property
    def amount(self) -> float:
        """Money spent on the shares, fee excluded."""
        return self.quantity * self.fill_price


@dataclass(frozen=True)
class Skipped:
    ticker: str
    reason: SkipReason

    @property
    def words(self) -> str:
        return REASONS[self.reason]


@dataclass(frozen=True)
class ContributionPlan:
    """What one date buys and carries."""

    #: The new money plus what the last date carried.
    budget: float
    lines: tuple[ContributionLine, ...] = ()
    skipped: tuple[Skipped, ...] = ()
    #: Why money is carried, in plain words (``None`` when it is all spent).
    reason: str | None = None

    @property
    def invested(self) -> float:
        return sum(line.amount for line in self.lines)

    @property
    def fees(self) -> float:
        return sum(line.fee for line in self.lines)

    @property
    def carried(self) -> float:
        """What is left for the next date."""
        return self.budget - self.invested - self.fees

    @property
    def cost_share(self) -> float:
        """Fees as a share of the money of the date."""
        return self.fees / self.budget if self.budget > 0 else 0.0

    def fills(self) -> list[tuple[str, float, float, float]]:
        """The buys as ``(ticker, quantity, price, fee)``, as a simulated
        fill at the expected price would book them."""
        return [(ln.ticker, ln.quantity, ln.fill_price, ln.fee) for ln in self.lines]

    def orders(
        self, *, as_of: date, strategy_id: str, portfolio_id: str | None = None
    ) -> list[Order]:
        """The buys as market orders with stable client ids, so a rerun of
        the same date sends nothing twice."""
        return [
            Order(
                client_id=make_client_id(
                    as_of=as_of,
                    strategy_id=strategy_id,
                    ticker=ln.ticker,
                    side="buy",
                    portfolio_id=portfolio_id,
                ),
                ticker=ln.ticker,
                side="buy",
                quantity=ln.quantity,
                strategy_id=strategy_id,
            )
            for ln in self.lines
        ]


def _check(amount: float, carry: float, targets: Mapping[str, float]) -> None:
    for name, value in (("amount", amount), ("carry", carry)):
        if not (math.isfinite(value) and value >= 0):
            raise ValueError(f"{name} must be zero or more, got {value!r}")
    bad = {t: w for t, w in targets.items() if not (math.isfinite(w) and w >= 0)}
    if bad:
        raise ValueError(f"target weights must be zero or more: {bad}")
    total = sum(targets.values())
    if total > 1.0 + 1e-6:
        raise ValueError(f"target weights add up to {total:.4f}, more than 1")


def _price(prices: Mapping[str, float], ticker: str) -> float | None:
    p = prices.get(ticker)
    return float(p) if p is not None and math.isfinite(p) and p > 0 else None


def distance_to_target(
    positions: Mapping[str, float],
    cash: float,
    prices: Mapping[str, float],
    targets: Mapping[str, float],
) -> float:
    """How far a book is from its mix: the root of the summed squared
    differences between each weight and its target, cash included (its
    target is what the weights leave). Unpriced tickers are left out."""
    values = {t: q * p for t, q in positions.items() if (p := _price(prices, t)) is not None}
    total = sum(values.values()) + cash
    if not total > 0:
        return 0.0
    names = {*values, *(t for t in targets if _price(prices, t) is not None)}
    priced_targets = {t: targets.get(t, 0.0) for t in names}
    cash_target = max(1.0 - sum(priced_targets.values()), 0.0)
    squares = sum((values.get(t, 0.0) / total - priced_targets[t]) ** 2 for t in names)
    return math.sqrt(squares + (cash / total - cash_target) ** 2)


def water_fill(gaps: Sequence[tuple[str, float]], money: float) -> dict[str, float]:
    """Money per ticker that lowers the largest gaps to one level.
    ``gaps`` are positive and sorted largest first. More money than the
    gaps is spread evenly over them."""
    total = sum(g for _, g in gaps)
    if money >= total:
        extra = (money - total) / len(gaps)
        return {t: g + extra for t, g in gaps}
    level = 0.0
    for j in range(1, len(gaps) + 1):
        top = gaps[:j]
        level = (sum(g for _, g in top) - money) / j
        if j == len(gaps) or level >= gaps[j][1]:
            break
    return {t: max(g - level, 0.0) for t, g in gaps}


@dataclass
class _Sizer:
    lots: LotRule | None
    asset_classes: Mapping[str, str]
    cost_model: CostModel | None
    prices: Mapping[str, float]

    def fill(self, ticker: str, quantity: float) -> tuple[float, float]:
        """Expected fill price and fee of a buy of ``quantity``."""
        price = self.prices[ticker]
        if self.cost_model is None or quantity <= 0:
            return price, 0.0
        cost = self.cost_model.cost(
            Trade(
                ticker=ticker,
                side="buy",
                quantity=quantity,
                price=price,
                asset_class=self.asset_classes.get(ticker, "equity"),  # type: ignore[arg-type]
            )
        )
        return cost.fill_price, cost.fee

    def spend(self, ticker: str, quantity: float) -> float:
        fill, fee = self.fill(ticker, quantity)
        return quantity * fill + fee

    def round(self, ticker: str, quantity: float) -> float:
        if self.lots is None or quantity <= 0:
            return max(quantity, 0.0)
        return self.lots.quantity(
            ticker, self.asset_classes.get(ticker), quantity, self.prices[ticker]
        )

    def step(self, ticker: str) -> float | None:
        if self.lots is None:
            return None
        spec = self.lots.spec(ticker, self.asset_classes.get(ticker))
        return spec.step

    def size(self, ticker: str, money: float) -> float:
        """The most shares ``money`` buys, fee included, rounded to lots."""
        if money <= 0:
            return 0.0
        fill, _ = self.fill(ticker, 1.0)
        quantity = money / fill
        for _ in range(4):  # the fee depends on the size: settle it
            spent = self.spend(ticker, quantity)
            if spent <= money + _EPS:
                break
            quantity *= money / spent
        quantity = self.round(ticker, quantity)
        step = self.step(ticker)
        for _ in range(_MAX_STEPS):
            if quantity <= 0 or self.spend(ticker, quantity) <= money + _EPS:
                return quantity
            if step:
                quantity = self.round(ticker, quantity - step)
            else:
                fill, fee = self.fill(ticker, quantity)
                quantity = self.round(ticker, min(quantity * (1 - 1e-9), (money - fee) / fill))
        return 0.0


def _buy_set(ranked: Sequence[tuple[str, float]], budget: float, sizer: _Sizer) -> dict[str, float]:
    """Quantities for the tickers of ``ranked``: water filled, rounded,
    then topped up from what rounding left, largest remaining gap first."""
    money = water_fill(ranked, budget)
    quantities = {t: sizer.size(t, m) for t, m in money.items()}
    gap = dict(ranked)
    for _ in range(_MAX_STEPS):
        left = budget - sum(sizer.spend(t, q) for t, q in quantities.items() if q > 0)
        best: tuple[float, str, float] | None = None
        for ticker in quantities:
            held_value = quantities[ticker] * sizer.prices[ticker]
            remaining = gap[ticker] - held_value
            if remaining <= _EPS:
                continue
            step = sizer.step(ticker)
            if not step:
                continue  # fractions spent the money already
            more = sizer.round(ticker, quantities[ticker] + step)
            if more <= quantities[ticker] + _EPS:
                continue
            extra = sizer.spend(ticker, more) - (
                sizer.spend(ticker, quantities[ticker]) if quantities[ticker] > 0 else 0.0
            )
            if extra <= left + _EPS and (best is None or remaining > best[0]):
                best = (remaining, ticker, more)
        if best is None:
            return quantities
        quantities[best[1]] = best[2]
    return quantities


def allocate_contribution(
    amount: float,
    *,
    targets: Mapping[str, float],
    positions: Mapping[str, float],
    prices: Mapping[str, float],
    carry: float = 0.0,
    other_cash: float = 0.0,
    lots: LotRule | None = None,
    asset_classes: Mapping[str, str] | None = None,
    cost_model: CostModel | None = None,
    max_cost_share: float = DEFAULT_MAX_COST_SHARE,
) -> ContributionPlan:
    """What ``amount`` (plus ``carry``) buys for a mix of ``targets``
    (weights of the book's value, adding up to at most 1) in a book that
    holds ``positions`` and ``other_cash`` that is not the plan's. See the
    module doc for the rules."""
    _check(amount, carry, targets)
    if not (math.isfinite(max_cost_share) and max_cost_share >= 0):
        raise ValueError(f"max_cost_share must be zero or more, got {max_cost_share!r}")
    budget = amount + carry
    classes = dict(asset_classes or {})
    priced = {t: p for t in {*targets, *positions} if (p := _price(prices, t)) is not None}
    unpriced = tuple(
        Skipped(t, "no_price") for t in sorted(targets) if targets[t] > 0 and t not in priced
    )
    if budget <= 0:
        return ContributionPlan(budget=budget, skipped=unpriced)
    held = sum(q * priced[t] for t, q in positions.items() if t in priced)
    value = held + max(other_cash, 0.0) + budget
    gaps = {
        t: targets[t] * value - positions.get(t, 0.0) * priced[t]
        for t in targets
        if t in priced and targets[t] > 0
    }
    ranked = sorted(((t, g) for t, g in gaps.items() if g > _EPS), key=lambda x: (-x[1], x[0]))
    if not ranked:
        return ContributionPlan(budget=budget, skipped=unpriced, reason=REASONS["on_target"])
    sizer = _Sizer(lots, classes, cost_model, priced)
    limit = max_cost_share * budget
    chosen: dict[str, float] | None = None
    k = len(ranked)
    while k > 0:
        quantities = _buy_set(ranked[:k], budget, sizer)
        bought = {t: q for t, q in quantities.items() if q > 0}
        fees = sum(sizer.fill(t, q)[1] for t, q in bought.items())
        if fees <= limit + _EPS:
            chosen = quantities
            break
        k -= 1
    skipped = list(unpriced)
    if chosen is None:
        skipped += [Skipped(t, "cost_limit") for t, _ in ranked]
        return ContributionPlan(budget=budget, skipped=tuple(skipped), reason=REASONS["cost_limit"])
    skipped += [Skipped(t, "cost_limit") for t, _ in ranked[k:]]
    skipped += [Skipped(t, "below_one_share") for t, q in chosen.items() if q <= 0]
    lines = []
    for ticker, _ in ranked[:k]:
        quantity = chosen[ticker]
        if quantity <= 0:
            continue
        fill, fee = sizer.fill(ticker, quantity)
        lines.append(ContributionLine(ticker, quantity, priced[ticker], fill, fee))
    plan = ContributionPlan(budget=budget, lines=tuple(lines), skipped=tuple(skipped))
    if not lines:
        return ContributionPlan(budget=budget, skipped=plan.skipped, reason=_why(plan.skipped))
    if not _closer(plan, positions, other_cash, priced, targets):
        return ContributionPlan(budget=budget, skipped=plan.skipped, reason=REASONS["not_closer"])
    if plan.carried > 0.005:
        return ContributionPlan(
            budget=budget,
            lines=plan.lines,
            skipped=plan.skipped,
            reason=_why(plan.skipped) or "whole shares leave the rest for the next date",
        )
    return plan


def _why(skipped: Sequence[Skipped]) -> str | None:
    reasons = {s.reason for s in skipped}
    for reason in ("cost_limit", "below_one_share", "no_price"):
        if reason in reasons:
            return REASONS[reason]
    return None


def _closer(
    plan: ContributionPlan,
    positions: Mapping[str, float],
    other_cash: float,
    prices: Mapping[str, float],
    targets: Mapping[str, float],
) -> bool:
    before = distance_to_target(positions, max(other_cash, 0.0) + plan.budget, prices, targets)
    after = dict(positions)
    for line in plan.lines:
        after[line.ticker] = after.get(line.ticker, 0.0) + line.quantity
    cash = max(other_cash, 0.0) + plan.carried
    return distance_to_target(after, cash, prices, targets) <= before + 1e-12


# ---- the plan's money, to the cent (REQ-LEAD-BUY-4) --------------------------------------

_CENT = Decimal("0.01")


def cents(value: float | Decimal) -> Decimal:
    """``value`` rounded to the cent, half up."""
    return Decimal(str(value)).quantize(_CENT, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class LedgerEntry:
    """One date of a plan, in cents."""

    due: date
    carried_in: Decimal
    deposited: Decimal
    invested: Decimal
    fees: Decimal
    #: What goes on to the next date. Negative when the fills cost more
    #: than planned: the difference came from the book's other cash.
    carried_out: Decimal


@dataclass(frozen=True)
class LedgerTotals:
    deposited: Decimal
    invested: Decimal
    fees: Decimal
    carried: Decimal


@dataclass
class PlanLedger:
    """A plan's deposits, buys, fees and carried money. Each fill's value
    and fee is rounded to the cent once, and the carry is what is left, so
    ``deposited == invested + fees + carried`` holds exactly."""

    entries: list[LedgerEntry] = field(default_factory=list[LedgerEntry])
    _positions: dict[str, float] = field(default_factory=dict[str, float])

    @property
    def carried(self) -> Decimal:
        return self.entries[-1].carried_out if self.entries else Decimal("0.00")

    def positions(self) -> dict[str, float]:
        """What the plan has bought so far, per ticker."""
        return dict(self._positions)

    def record(
        self,
        due: date,
        deposit: float,
        fills: Sequence[tuple[str, float, float, float]],
    ) -> LedgerEntry:
        """Book one date: ``deposit`` and its ``(ticker, quantity, price,
        fee)`` fills."""
        carried_in = self.carried
        deposited = cents(deposit)
        invested = sum((cents(q * p) for _, q, p, _ in fills), Decimal("0.00"))
        fees = sum((cents(f) for _, _, _, f in fills), Decimal("0.00"))
        entry = LedgerEntry(
            due=due,
            carried_in=carried_in,
            deposited=deposited,
            invested=invested,
            fees=fees,
            carried_out=carried_in + deposited - invested - fees,
        )
        for ticker, quantity, _, _ in fills:
            self._positions[ticker] = self._positions.get(ticker, 0.0) + quantity
        self.entries.append(entry)
        return entry

    def totals(self) -> LedgerTotals:
        zero = Decimal("0.00")
        return LedgerTotals(
            deposited=sum((e.deposited for e in self.entries), zero),
            invested=sum((e.invested for e in self.entries), zero),
            fees=sum((e.fees for e in self.entries), zero),
            carried=self.carried,
        )


# ---- the person's own standing order (REQ-LEAD-CASH-1) -----------------------------------

#: Business days a bank transfer is given to arrive before a plan buys.
STANDING_ORDER_LEAD_DAYS = 3


def standing_order_day(buy_day: date, lead_days: int = STANDING_ORDER_LEAD_DAYS) -> date:
    """The latest day the person's standing order at their bank should go
    out for money to be there on ``buy_day``: ``lead_days`` business days
    (Monday to Friday) before it. Stonks never moves money from a bank or
    a card; the plan page tells the person to set this up themselves."""
    day = buy_day
    left = lead_days
    while left > 0:
        day -= timedelta(days=1)
        if day.weekday() < 5:
            left -= 1
    return day
