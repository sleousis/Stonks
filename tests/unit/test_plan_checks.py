"""A plan's buys before it is saved: every limit that would cut one is
named (REQ-LEAD-BUY-3), and the cost is shown in the plan's currency and as
a share of the amount, with a warning above 1% (REQ-LEAD-COST-1)."""

from __future__ import annotations

import pytest

from stonks.backtest.costs import FixedCostModel
from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.execution.fx_conversion import FxConversionSettings
from stonks.portfolio.contributions import allocate_contribution
from stonks.production.plan_checks import check_plan_limits, estimate_plan_cost

PRICES = {"A.US": 100.0, "B.US": 50.0}
CLASSES = {"A.US": "equity", "B.US": "equity"}


def _plan(amount: float = 1_000.0, **kw):
    return allocate_contribution(
        amount,
        targets={"A.US": 0.8, "B.US": 0.2},
        positions={},
        prices=PRICES,
        cost_model=kw.pop("cost_model", None),
        **kw,
    )


def test_a_cap_per_ticker_that_cuts_a_buy_is_named():
    plan = _plan()
    book = Portfolio(cash=1_000.0)
    report = check_plan_limits(plan, book, PRICES, CLASSES, RiskPolicy(max_weight_per_ticker=0.5))
    (cut,) = report.cuts
    assert cut.ticker == "A.US" and cut.rule == "max_weight_per_ticker"
    assert cut.allowed < cut.asked
    assert "max_weight_per_ticker" in report.names()
    # the orders that would go out are the ones the rules allow
    by = {o.ticker: o.quantity for o in report.orders}
    assert by["A.US"] == pytest.approx(cut.allowed)


def test_the_smallest_order_rule_is_named_too():
    plan = _plan(100.0)
    report = check_plan_limits(
        plan, Portfolio(cash=100.0), PRICES, CLASSES, RiskPolicy(min_order_notional=50.0)
    )
    assert [c.rule for c in report.cuts] == ["min_order_notional"]
    assert report.cuts[0].ticker == "B.US" and report.cuts[0].allowed == 0.0


def test_no_limit_cuts_a_plan_inside_them():
    report = check_plan_limits(_plan(), Portfolio(cash=1_000.0), PRICES, CLASSES, RiskPolicy())
    assert report.cuts == () and len(report.orders) == 2


def test_cost_in_the_plans_currency_and_as_a_share_of_the_amount():
    plan = _plan(200.0, cost_model=FixedCostModel(fee_per_trade=1.0), max_cost_share=0.05)
    estimate = estimate_plan_cost(plan, plan_currency="USD", currencies={})
    assert estimate.commission == pytest.approx(2.0)
    assert estimate.conversion == 0.0
    assert estimate.share == pytest.approx(0.01)
    assert estimate.warn is False
    assert [line.ticker for line in estimate.lines] == ["A.US", "B.US"]


def test_a_conversion_is_costed_once_per_currency_and_warns_above_one_percent():
    plan = _plan(200.0)
    estimate = estimate_plan_cost(
        plan,
        plan_currency="EUR",
        currencies={"A.US": "USD", "B.US": "USD"},
        rate=lambda cur: 0.9 if cur == "USD" else None,  # 0.9 EUR per USD
        fx=FxConversionSettings(commission_min=2.0, commission_bps=0.2, spread_bps=1.0),
    )
    # one conversion of about 180 EUR: the 2 EUR minimum and the spread
    assert estimate.conversion == pytest.approx(2.0 + 180.0 * 1e-4, rel=1e-3)
    assert estimate.share > 0.01 and estimate.warn is True
    assert estimate.currency == "EUR"


def test_a_missing_rate_says_the_cost_is_unknown():
    plan = _plan(200.0)
    estimate = estimate_plan_cost(
        plan, plan_currency="EUR", currencies={"A.US": "USD"}, rate=lambda cur: None
    )
    assert estimate.unknown_currencies == ("USD",)
