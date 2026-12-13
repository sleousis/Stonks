"""REQ-PORT-RULE-23: the risk step times every rule it runs and logs a slow
rule with its name and time, and a slow step for the whole book."""

from __future__ import annotations

import time
from collections.abc import Sequence

import pytest
import structlog
from structlog.testing import capture_logs

from stonks.core.types import Order, Portfolio
from stonks.production import risk as risk_module
from stonks.production import rules as rules_module
from stonks.production.risk import RiskPolicy, apply_risk
from stonks.production.rules import RiskAdjustment, RiskContext, RiskRule

PRICES = {"A.US": 10.0, "B.US": 20.0}
CLASSES = {"A.US": "equity", "B.US": "equity"}


@pytest.fixture(autouse=True)
def _fresh_logger(monkeypatch):
    """A logger first used after ``configure_logging`` keeps its processors,
    so another test in this worker can hide the lines from ``capture_logs``."""
    monkeypatch.setattr(risk_module, "_log", structlog.get_logger(risk_module.__name__))


def _orders() -> list[Order]:
    return [
        Order(client_id="b:A", ticker="A.US", side="buy", quantity=10),
        Order(client_id="s:B", ticker="B.US", side="sell", quantity=5),
    ]


def _book() -> Portfolio:
    return Portfolio(cash=10_000.0, positions={"B.US": 10.0})


@pytest.fixture(autouse=True)
def _fresh_logger(monkeypatch):
    """An earlier test in the same worker may have used the risk logger,
    which structlog then caches with the real processors, so
    ``capture_logs`` would see nothing. A fresh lazy logger avoids that."""
    monkeypatch.setattr(risk_module, "_log", structlog.get_logger("stonks.production.risk"))


def _slow_events(logs: list[dict]) -> list[dict]:
    return [e for e in logs if e["event"] == "risk.rule_slow"]


def test_every_rule_that_ran_has_a_time_on_the_result():
    policy = RiskPolicy(max_weight_per_ticker=0.5, min_order_notional=1.0)
    result = apply_risk(_orders(), _book(), PRICES, CLASSES, policy)
    # The order rules of one pass are timed one by one, not as a group.
    assert "max_weight_per_ticker" in result.rule_seconds
    assert "min_order_notional" in result.rule_seconds
    assert not any("," in name for name in result.rule_seconds)
    assert all(seconds >= 0.0 for seconds in result.rule_seconds.values())


def test_timings_do_not_change_result_equality():
    policy = RiskPolicy()
    first = apply_risk(_orders(), _book(), PRICES, CLASSES, policy)
    second = apply_risk(_orders(), _book(), PRICES, CLASSES, policy)
    assert first == second


def test_a_rule_over_the_threshold_is_logged_with_its_name_and_time(monkeypatch):
    monkeypatch.setattr(risk_module, "SLOW_RULE_SECONDS", 0.0)
    policy = RiskPolicy(max_weight_per_ticker=0.5)
    with capture_logs() as logs:
        result = apply_risk(_orders(), _book(), PRICES, CLASSES, policy)
    slow = _slow_events(logs)
    assert {e["rule"] for e in slow} == set(result.rule_seconds)
    for event in slow:
        assert event["log_level"] == "warning"
        assert event["seconds"] >= 0.0
        assert event["threshold_seconds"] == 0.0


def test_rules_under_the_threshold_are_not_logged(monkeypatch):
    # Thresholds far above any real time, so a loaded machine cannot trip them.
    monkeypatch.setattr(risk_module, "SLOW_RULE_SECONDS", 60.0)
    monkeypatch.setattr(risk_module, "SLOW_STEP_SECONDS", 60.0)
    with capture_logs() as logs:
        apply_risk(_orders(), _book(), PRICES, CLASSES, RiskPolicy(max_weight_per_ticker=0.5))
    assert _slow_events(logs) == []
    assert [e for e in logs if e["event"] == "risk.step_slow"] == []


def test_a_slow_whole_step_names_its_slowest_rule(monkeypatch):
    monkeypatch.setattr(risk_module, "SLOW_STEP_SECONDS", 0.0)
    with capture_logs() as logs:
        result = apply_risk(
            _orders(), _book(), PRICES, CLASSES, RiskPolicy(max_weight_per_ticker=0.5)
        )
    [step] = [e for e in logs if e["event"] == "risk.step_slow"]
    assert step["slowest_rule"] == max(result.rule_seconds, key=result.rule_seconds.__getitem__)
    assert step["rules"] == len(result.rule_seconds)
    assert step["orders"] == 2


class _SlowBatchRule(RiskRule):
    name = "bench_slow_batch"
    order = 3

    def apply(
        self, orders: Sequence[Order], ctx: RiskContext
    ) -> tuple[list[Order], list[RiskAdjustment]]:
        time.sleep(0.05)
        return list(orders), []


def test_a_batch_rule_is_timed_by_its_own_name(monkeypatch):
    real = rules_module.registered_rules

    def with_slow_rule() -> list[RiskRule]:
        return sorted([*real(), _SlowBatchRule()], key=lambda r: r.order)

    monkeypatch.setattr(rules_module, "registered_rules", with_slow_rule)
    monkeypatch.setattr(risk_module, "SLOW_RULE_SECONDS", 0.04)
    with capture_logs() as logs:
        result = apply_risk(_orders(), _book(), PRICES, CLASSES, RiskPolicy())
    assert result.rule_seconds["bench_slow_batch"] >= 0.04
    slow = {e["rule"]: e["seconds"] for e in _slow_events(logs)}
    assert slow["bench_slow_batch"] >= 0.04
