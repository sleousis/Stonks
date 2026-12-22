"""Every refusal or shrink keeps the rule, the limit and the value seen
(REQ-EXEC-SAFE-15), and they travel with the adjustment's dict onto the
run summary, the ticket and a manual order's refusal."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta

import pytest

from stonks.config import RiskPolicy
from stonks.core.types import Portfolio
from stonks.production.live.context import LiveContext
from stonks.production.live.trades import ClosedTrade
from stonks.production.risk import apply_risk
from stonks.production.rules import RiskAdjustment, registered_rules
from stonks.production.rules._manual import ManualContext
from stonks.production.rules.circuit_breaker import CircuitBreakerSettings, breaker_trips
from tests.fixtures.risk_rules import AS_OF, bars, buy, context, sell
from tests.fixtures.risk_rules import policy as rule_policy
from tests.unit import test_account_rules as accounts
from tests.unit import test_rules_options as options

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


# ---- the rules that once carried a reason only ----------------------------------------


def _rule(name: str):
    return next(r for r in registered_rules() if r.name == name)


def _numbers(name: str, orders, ctx) -> tuple[float | None, float | None]:
    _, adjustments = _rule(name).apply(orders, ctx)
    first = adjustments[0]
    assert first.rule == name
    return first.limit, first.observed


@pytest.mark.parametrize(
    ("name", "settings", "expected"),
    [
        ("stop_cooldown", {"cooldown_days": 5}, (5.0, 1.0)),
        ("stop_guard", {"max_stops": 2, "window_days": 7}, (2.0, 3.0)),
        ("losing_lock", {"max_consecutive_losses": 2}, (2.0, 3.0)),
        ("losing_lock", {"max_loss_pct": 0.05}, (0.05, pytest.approx(0.1))),
    ],
)
def test_protections_keep_their_limit_and_what_they_counted(name, settings, expected):
    trades = tuple(
        ClosedTrade("s1", "A.US", AS_OF - timedelta(days=d), pnl=-10.0, stop=True, notional=100.0)
        for d in (3, 2, 1)
    )
    ctx = context(
        Portfolio(cash=1e6),
        {"A.US": 10.0},
        rule_policy(**{name: settings}),
        live=LiveContext(portfolio_id="pf", closed_trades=trades),
    )
    assert _numbers(name, [replace(buy("A.US", 1.0), strategy_id="s1")], ctx) == expected


@pytest.mark.parametrize(
    ("settings", "manual", "expected"),
    [
        ({"cooldown_minutes": 60}, {"last_losing_exit_at": timedelta(minutes=20)}, (60.0, 20.0)),
        ({"max_entries_per_day": 3}, {"entries_today": 4}, (3.0, 4.0)),
        ({"max_daily_loss": 500.0}, {"pnl_today": -600.0}, (500.0, 600.0)),
        # a yes or no rule: nothing allowed of the 7 asked for
        ({}, {"live": True}, (0.0, 7.0)),
    ],
)
def test_manual_discipline_keeps_its_numbers(settings, manual, expected):
    now = datetime(2026, 4, 2, 15, 0, tzinfo=UTC)
    if "last_losing_exit_at" in manual:
        manual = {"last_losing_exit_at": now - manual["last_losing_exit_at"]}
    ctx = context(
        Portfolio(cash=1e6),
        {"A.US": 10.0},
        rule_policy(manual_discipline={"enabled": True, **settings}),
        manual=ManualContext(now=now, **manual),
    )
    assert _numbers("manual_discipline", [buy("A.US", 7.0)], ctx) == expected


def test_the_squeeze_guard_keeps_the_rise_on_the_block_and_the_forced_cover():
    ctx = context(
        Portfolio(cash=15_000.0, positions={"X": -100.0}),
        {"X": 60.0},
        rule_policy(squeeze_guard={"spike_pct": 0.15}),
        history={"X": bars([50.0] * 30 + [60.0])},
        allow_short=True,
    )
    _, adjustments = _rule("squeeze_guard").apply(
        [replace(sell("X", 5.0), position_effect="open")], ctx
    )
    assert len(adjustments) == 2
    assert {(a.limit, round(a.observed, 6)) for a in adjustments} == {(0.15, 0.2)}


def test_option_rules_keep_the_limit_in_money_and_what_the_unit_needs():
    call = options.c(100)
    unit = options.combo("a", options.ComboLeg("buy", 10, call))
    ctx = options.ctx_for(
        {"option_greek_limits": {"max_dollar_delta": 0.3}}, options.view(call), positions={}
    )
    limit, seen = _numbers("option_greek_limits", unit, ctx)
    assert limit == pytest.approx(30_000.0) and seen == pytest.approx(50_000.0)

    put = options.c(90, "put")
    short = options.combo("p", options.ComboLeg("sell", 1, put))
    ctx = options.ctx_for(
        {"short_option_guard": {"enabled": True}}, options.view(put), cash=1_000.0
    )
    limit, seen = _numbers("short_option_guard", short, ctx)
    assert limit == pytest.approx(1_200.0) and seen == pytest.approx(9_000.0)


def test_a_rule_with_no_measure_keeps_what_it_allows_against_what_was_asked():
    dropped = RiskAdjustment("A", "buy", "restricted", 10.0, 0.0, "on your list")
    assert (dropped.limit, dropped.observed) == (0.0, 10.0)
    note = RiskAdjustment("A", "buy", "price_band", 10.0, 10.0, "limit set")
    assert (note.limit, note.observed) == (None, None)


def test_account_rules_keep_the_day_trade_count_and_the_wash_sale_window():
    margin = accounts.profile(account_type="margin")
    used = (accounts.AS_OF,) * 3
    inputs = accounts.inputs(
        margin, account=accounts.account(account_type="margin"), day_trades=used
    )
    _, [pdt, *_] = accounts.run([accounts.buy("AAPL.US", 1.0)], inputs)
    assert (pdt.rule, pdt.limit, pdt.observed) == ("pdt", 3.0, 3.0)
    sold = {"AAPL.US": accounts.AS_OF - timedelta(days=10)}
    _, [wash] = accounts.run([accounts.buy("AAPL.US", 1.0)], accounts.inputs(loss_sales=sold))
    assert (wash.rule, wash.action, wash.limit, wash.observed) == ("wash_sale", "note", 30.0, 10.0)
