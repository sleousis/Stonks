"""The share-count cap for live books (REQ-EXEC-SAFE-11): a per-order cap
on the number of shares, per instrument, next to the notional caps. An
instrument with no cap of its own gets a conservative default, never none.
Closing orders always pass (P28) and paper books are left alone."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from stonks.core.types import Portfolio
from stonks.production.live.context import LiveContext
from stonks.production.risk import apply_risk
from stonks.production.rules import registered_rules
from tests.fixtures.risk_rules import buy, context, policy, sell

PRICES = {"A.US": 1.0, "B.US": 2.0}


def live() -> LiveContext:
    return LiveContext(portfolio_id="pf_live", allocation=1e9)


def rule():
    return next(r for r in registered_rules() if r.name == "live_share_caps")


def test_safe11_the_rule_is_registered_and_on_by_default_with_a_finite_default():
    from stonks.config import load_settings

    assert rule().enabled(policy())
    shipped = load_settings().production.risk.rules.live_share_caps
    assert shipped.max_order_shares == 1_000.0
    assert shipped.per_instrument == {}


def test_safe11_the_default_can_never_be_turned_off():
    with pytest.raises(ValidationError):
        policy(live_share_caps={"max_order_shares": None})
    with pytest.raises(ValidationError):
        policy(live_share_caps={"max_order_shares": 0})
    with pytest.raises(ValidationError):
        policy(live_share_caps={"per_instrument": {"A.US": -5}})


def test_safe11_an_instrument_with_no_cap_uses_the_default():
    pol = policy(live_share_caps={"max_order_shares": 300.0})
    ctx = context(Portfolio(cash=1e9), PRICES, pol, live=live())
    kept, adj = rule().apply([buy("A.US", 1_000.0)], ctx)
    assert kept[0].quantity == pytest.approx(300.0)
    [cut] = adj
    assert cut.rule == "live_share_caps"
    assert "300" in cut.reason and "1,000" in cut.reason


def test_safe11_a_per_instrument_cap_applies_and_only_lowers():
    pol = policy(
        live_share_caps={"max_order_shares": 500.0, "per_instrument": {"A.US": 50.0, "B.US": 9e9}}
    )
    ctx = context(Portfolio(cash=1e9), PRICES, pol, live=live())
    kept, _ = rule().apply([buy("A.US", 200.0), buy("B.US", 2_000.0)], ctx)
    got = {o.ticker: o.quantity for o in kept}
    assert got["A.US"] == pytest.approx(50.0)
    # a per-instrument cap above the default never raises it
    assert got["B.US"] == pytest.approx(500.0)


def test_safe11_closing_orders_and_paper_books_are_left_alone():
    pol = policy(live_share_caps={"max_order_shares": 10.0})
    book = Portfolio(cash=0.0, positions={"A.US": 5_000.0})
    ctx = context(book, PRICES, pol, live=live())
    close = [sell("A.US", 5_000.0)]
    assert rule().apply(close, ctx) == (close, [])
    paper = context(Portfolio(cash=1e9), PRICES, pol)
    opening = [buy("A.US", 5_000.0)]
    assert rule().apply(opening, paper) == (opening, [])


def test_safe11_it_runs_alongside_the_notional_caps():
    pol = policy(
        live_share_caps={"max_order_shares": 100.0},
        live_notional_caps={"max_order_notional": 150.0, "max_day_notional": 1e6},
    )
    ctx = context(Portfolio(cash=1e9), PRICES, pol, live=live())
    out = apply_risk(
        [buy("A.US", 1_000.0), buy("B.US", 1_000.0)],
        ctx.portfolio,
        PRICES,
        {},
        pol,
        context=ctx,
    )
    got = {o.ticker: o.quantity for o in out.orders}
    assert got["A.US"] == pytest.approx(100.0)  # the share cap is tighter
    assert got["B.US"] == pytest.approx(75.0)  # the notional cap is tighter


def test_safe11_a_portfolio_may_only_tighten_the_share_caps():
    from stonks.production.rules.settings import RuleSettings, tighter_rule_settings

    base = RuleSettings.model_validate(
        {"live_share_caps": {"max_order_shares": 1_000.0, "per_instrument": {"A.US": 100.0}}}
    )
    looser = {"live_share_caps": {"max_order_shares": 9_000.0, "per_instrument": {"A.US": 900.0}}}
    merged = tighter_rule_settings(base, looser)
    assert merged.live_share_caps.max_order_shares == 1_000.0
    assert merged.live_share_caps.per_instrument == {"A.US": 100.0}
    tighter = tighter_rule_settings(
        base,
        {"live_share_caps": {"max_order_shares": 200.0, "per_instrument": {"B.US": 20.0}}},
    )
    assert tighter.live_share_caps.max_order_shares == 200.0
    assert tighter.live_share_caps.per_instrument == {"A.US": 100.0, "B.US": 20.0}
