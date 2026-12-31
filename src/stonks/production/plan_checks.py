"""A plan's buys checked before the plan is saved (REQ-LEAD-BUY-3,
REQ-LEAD-COST-1).

- :func:`check_plan_limits` runs a date's buys through the same risk rules
  every other order passes (:func:`stonks.production.risk.apply_risk`: caps,
  halts, the cash buffer, the smallest order, and with a context the live
  safeguards). It returns the orders the rules allow and names each limit
  that would cut a buy, so the person sees it before saving. A plan meets
  the same limits as any other order, with one exception (decision LEAD4):
  one broad fund a trader confirmed may be the whole of a fixed mix plan
  (:mod:`stonks.plans.whole_fund`, ``RiskContext.whole_fund``).
- :func:`estimate_plan_cost` gives the commission and the conversion cost of
  a date in the plan's currency and as a share of its amount, and warns above
  1%. A conversion is costed once per currency for the whole date, with the
  conversion settings of :mod:`stonks.execution.fx_conversion`, and the
  smallest fee those conversions can cost is given on its own so the plan
  page shows it first (REQ-LEAD-COST-3). The broker converts once per
  currency for the date too (``BatchFunder.prefund``).

Both are pure over what they are given: no lake, no state, no broker.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from stonks.backtest.costs import CostModel
from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.execution.fx_conversion import FxConversionSettings, plan_conversion
from stonks.portfolio.contributions import ContributionPlan
from stonks.production.risk import apply_risk
from stonks.production.rules import RiskContext

__all__ = [
    "COST_WARNING_SHARE",
    "LimitCut",
    "PlanCostEstimate",
    "PlanCostLine",
    "PlanLimitReport",
    "check_plan_limits",
    "estimate_plan_cost",
]

#: Above this share of the amount, the plan warns about its cost.
COST_WARNING_SHARE = 0.01


@dataclass(frozen=True)
class LimitCut:
    """One limit that would cut one of the plan's buys."""

    ticker: str
    rule: str
    asked: float
    allowed: float
    reason: str


@dataclass(frozen=True)
class PlanLimitReport:
    orders: tuple = ()
    cuts: tuple[LimitCut, ...] = ()
    #: Rules that raised: the plan's buys were dropped, as for any order.
    failed_rules: Mapping[str, str] = field(default_factory=dict)

    def names(self) -> list[str]:
        """The limits that would cut a buy, each once, in order."""
        return list(dict.fromkeys(c.rule for c in self.cuts))


def check_plan_limits(
    plan: ContributionPlan,
    portfolio: Portfolio,
    prices: Mapping[str, float],
    asset_classes: Mapping[str, str],
    policy: RiskPolicy,
    *,
    as_of: date | None = None,
    strategy_id: str = "plan",
    cost_model: CostModel | None = None,
    context: RiskContext | None = None,
) -> PlanLimitReport:
    """The plan's buys after every limit, and each limit that cut one.
    ``portfolio`` is the book with the plan's money already in its cash."""
    orders = plan.orders(as_of=as_of or datetime.now(UTC).date(), strategy_id=strategy_id)
    result = apply_risk(
        orders,
        portfolio,
        prices,
        asset_classes,
        policy,
        cost_model=cost_model,
        context=context,
    )
    cuts = tuple(
        LimitCut(
            ticker=a.ticker,
            rule=a.rule,
            asked=a.original_quantity,
            allowed=a.adjusted_quantity,
            reason=a.reason,
        )
        for a in result.adjustments
        if a.cuts
    )
    return PlanLimitReport(
        orders=tuple(result.orders), cuts=cuts, failed_rules=dict(result.failed_rules)
    )


@dataclass(frozen=True)
class PlanCostLine:
    ticker: str
    #: The commission, in the plan's currency.
    commission: float
    #: The instrument's currency.
    currency: str


@dataclass(frozen=True)
class PlanCostEstimate:
    """What one date of a plan costs, in the plan's currency. Estimates:
    the page says "about"."""

    currency: str
    amount: float
    lines: tuple[PlanCostLine, ...]
    commission: float
    conversion: float
    #: Currencies with no rate to the plan's: their cost is not known.
    unknown_currencies: tuple[str, ...] = ()
    #: How many conversions the date makes: one per foreign currency.
    conversions: int = 0
    #: The smallest fee those conversions cost, whatever the amount, in the
    #: plan's currency (REQ-LEAD-COST-3). The plan page shows it first.
    minimum_conversion_fee: float = 0.0

    @property
    def total(self) -> float:
        return self.commission + self.conversion

    @property
    def share(self) -> float:
        """The cost as a share of the amount."""
        return self.total / self.amount if self.amount > 0 else 0.0

    @property
    def warn(self) -> bool:
        return self.share > COST_WARNING_SHARE


def estimate_plan_cost(
    plan: ContributionPlan,
    *,
    plan_currency: str,
    currencies: Mapping[str, str],
    rate: Callable[[str], float | None] | None = None,
    fx: FxConversionSettings | None = None,
) -> PlanCostEstimate:
    """The commission and conversion cost of ``plan``'s buys.
    ``currencies`` gives each ticker's currency (the plan's when missing).
    ``rate(currency)`` is units of the plan's currency per unit of it."""
    base = plan_currency.upper()
    settings = fx or FxConversionSettings()
    lines: list[PlanCostLine] = []
    foreign: dict[str, float] = {}
    unknown: set[str] = set()
    for line in plan.lines:
        cur = (currencies.get(line.ticker) or base).upper()
        if cur == base:
            factor: float | None = 1.0
        else:
            factor = rate(cur) if rate is not None else None
            foreign[cur] = foreign.get(cur, 0.0) + line.amount + line.fee
        if factor is None or not factor > 0:
            unknown.add(cur)
            continue
        lines.append(PlanCostLine(line.ticker, line.fee * factor, cur))
    conversion = 0.0
    conversions = 0
    for cur, needed in sorted(foreign.items()):
        if cur in unknown:
            continue
        conversions += 1
        factor = rate(cur) if rate is not None else None
        assert factor is not None
        conversion += plan_conversion(
            needed, base=base, foreign=cur, rate=factor, settings=settings
        ).cost
    return PlanCostEstimate(
        currency=base,
        amount=plan.budget,
        lines=tuple(lines),
        commission=sum(line.commission for line in lines),
        conversion=conversion,
        unknown_currencies=tuple(sorted(unknown)),
        conversions=conversions,
        minimum_conversion_fee=conversions * settings.commission_min,
    )
