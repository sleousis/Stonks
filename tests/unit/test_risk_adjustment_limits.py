"""Every refusal or shrink keeps the rule, the limit and the value seen
(REQ-EXEC-SAFE-15), and they travel with the adjustment's dict onto the
run summary, the ticket and a manual order's refusal."""

from __future__ import annotations

from datetime import date, timedelta

import pytest

from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.production.risk import apply_risk
from stonks.production.rules import RiskAdjustment
from stonks.production.rules.circuit_breaker import CircuitBreakerSettings, breaker_trips
from tests.fixtures.risk_rules import buy, sell

PRICES = {"A": 10.0, "H": 5.0}
CLASSES = dict.fromkeys(PRICES, "equity")


def _one(policy: RiskPolicy, orders, portfolio: Portfolio) -> RiskAdjustment:
    [adj] = apply_risk(orders, portfolio, PRICES, CLASSES, policy).adjustments
    return adj


def test_the_dict_carries_the_limit_and_the_value_seen():
    adj = RiskAdjustment("A", "buy", "cap", 10.0, 5.0, "why", limit=0.1, observed=0.2)
    assert adj.as_dict()["limit"] == 0.1 and adj.as_dict()["observed"] == 0.2


def test_a_weight_cap_keeps_the_cap_and_the_weight_asked_for():
    adj = _one(RiskPolicy(max_weight_per_ticker=0.1), [buy("A", 50)], Portfolio(cash=1_000.0))
    assert adj.rule == "max_weight_per_ticker"
    assert adj.limit == 0.1 and adj.observed == pytest.approx(0.5)


def test_the_open_position_count_keeps_the_count():
    adj = _one(
        RiskPolicy(max_open_positions=1),
        [buy("A", 1)],
        Portfolio(cash=1_000.0, positions={"H": 1.0}),
    )
    assert (adj.rule, adj.limit, adj.observed) == ("max_open_positions", 1.0, 1.0)


def test_the_minimum_notional_keeps_the_minimum_and_the_notional():
    adj = _one(RiskPolicy(min_order_notional=100.0), [buy("A", 2)], Portfolio(cash=1_000.0))
    assert (adj.limit, adj.observed) == (100.0, 20.0)


def test_a_sell_over_the_holding_keeps_the_holding_and_the_ask():
    adj = _one(RiskPolicy(), [sell("H", 30)], Portfolio(cash=0.0, positions={"H": 10.0}))
    assert (adj.rule, adj.limit, adj.observed) == ("sell_exceeds_position", 10.0, 30.0)


def test_a_breaker_trip_keeps_the_limit_and_the_loss():
    day = date(2026, 3, 18)
    curve = [(day - timedelta(days=1), 100.0), (day, 90.0)]
    [trip] = breaker_trips(curve, day, CircuitBreakerSettings(max_day_loss=0.05))
    assert trip.limit == 0.05 and trip.observed == pytest.approx(0.10)
