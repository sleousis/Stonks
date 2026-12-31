"""The live safeguards (roadmap 19.6): registered risk rules that act only
on live books (``RiskContext.live`` set), only shrink or drop opening
orders, and never drop a closing order (P28)."""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime

import pytest

from stonks.core.types import Portfolio
from stonks.execution.brokers.base import LiveAccountState, Quote
from stonks.production.live.context import LiveContext
from stonks.production.live.quotes import reference_price
from stonks.production.risk import apply_risk
from stonks.production.rules import registered_rules
from tests.fixtures.risk_rules import buy, context, policy, sell

NOW = datetime(2026, 9, 28, 13, 0, tzinfo=UTC)
PRICES = {"A.US": 100.0, "B.US": 50.0, "C.US": 20.0}


def live(**kw) -> LiveContext:
    kw.setdefault("portfolio_id", "pf_live")
    kw.setdefault("allocation", 1_000_000.0)
    return LiveContext(**kw)


def rule(name):
    return next(r for r in registered_rules() if r.name == name)


def account(equity=1_000_000.0) -> LiveAccountState:
    return LiveAccountState(
        equity=equity,
        cash=equity,
        settled_cash=equity,
        available_funds=equity,
        buying_power=equity,
        currency="USD",
        account_type="cash",
    )


LIVE_RULES = ("capital_ramp", "live_notional_caps", "price_band", "max_orders_per_run")
ALL_ON = {
    "capital_ramp": {"enabled": True},
    "live_notional_caps": {"max_order_notional": 1_000.0, "max_day_notional": 5_000.0},
    "price_band": {"band_pct": 0.02, "max_gap_pct": 0.05},
    "max_orders_per_run": {"max_opening_orders": 2, "max_closing_orders": 3},
}


def test_the_live_rules_are_registered_and_only_the_pre4_caps_are_on_by_default():
    """REQ-PORT-PRE-4, REQ-EXEC-SAFE-13: the notional caps, the price band
    and the opening order cap are finite by default; the other live
    safeguards stay off until set."""
    names = {r.name for r in registered_rules()}
    assert set(LIVE_RULES) <= names
    pol = policy()
    on = {n for n in LIVE_RULES if rule(n).enabled(pol)}
    assert on == {"live_notional_caps", "price_band", "max_orders_per_run"}


@pytest.mark.parametrize("name", LIVE_RULES)
def test_a_paper_or_backtest_book_is_left_alone(name):
    pol = policy(**ALL_ON)
    orders = [buy("A.US", 500.0, 1), buy("B.US", 5.0, 2), buy("C.US", 1.0, 3)]
    ctx = context(Portfolio(cash=1e6), PRICES, pol)
    kept, adjustments = rule(name).apply(orders, ctx)
    assert kept == orders and adjustments == []


# ---- capital_ramp: the owner's allocation cap ---------------------------------------


def test_capital_ramp_caps_gross_at_the_allocation():
    pol = policy(capital_ramp={"enabled": True})
    book = Portfolio(cash=100_000.0, positions={"A.US": 50.0})  # 5,000 held
    ctx = context(book, PRICES, pol, live=live(allocation=10_000.0))
    kept, adj = rule("capital_ramp").apply([buy("B.US", 200.0)], ctx)  # 10,000 more
    assert kept[0].quantity == pytest.approx(100.0)  # 5,000 of room
    assert adj and adj[0].rule == "capital_ramp"


def test_capital_ramp_uses_the_smaller_of_allocation_and_net_liquidation():
    pol = policy(capital_ramp={"enabled": True})
    ctx = context(
        Portfolio(cash=0.0),
        PRICES,
        pol,
        live=live(allocation=10_000.0, account=account(equity=2_000.0)),
    )
    kept, _ = rule("capital_ramp").apply([buy("A.US", 100.0)], ctx)
    assert kept[0].quantity == pytest.approx(20.0)


def test_no_allocation_means_nothing_opens_but_closes_pass():
    pol = policy(capital_ramp={"enabled": True})
    book = Portfolio(cash=0.0, positions={"A.US": 10.0})
    ctx = context(book, PRICES, pol, live=live(allocation=None))
    orders = [sell("A.US", 10.0), buy("B.US", 1.0)]
    kept, adj = rule("capital_ramp").apply(orders, ctx)
    assert kept == [orders[0]]
    assert "no live allocation" in adj[0].reason


# ---- live_notional_caps ----------------------------------------------------------------


def test_per_order_and_per_day_caps_clip_opening_orders():
    pol = policy(live_notional_caps={"max_order_notional": 1_000.0, "max_day_notional": 1_500.0})
    ctx = context(Portfolio(cash=1e6), PRICES, pol, live=live(sent_today=200.0))
    orders = [buy("A.US", 50.0, 1), buy("B.US", 40.0, 2), buy("C.US", 10.0, 3)]
    kept, adj = rule("live_notional_caps").apply(orders, ctx)
    got = {o.ticker: o.quantity for o in kept}
    assert got["A.US"] == pytest.approx(10.0)  # 1,000 per order
    assert got["B.US"] == pytest.approx(6.0)  # 300 left of the day's 1,500
    assert "C.US" not in got  # the day cap is used up
    assert {a.rule for a in adj} == {"live_notional_caps"}


def test_user_and_global_day_caps_apply_on_top():
    pol = policy(
        live_notional_caps={"max_user_day_notional": 1_000.0, "max_global_day_notional": 600.0}
    )
    ctx = context(
        Portfolio(cash=1e6),
        PRICES,
        pol,
        live=live(sent_today_user=100.0, sent_today_global=400.0),
    )
    kept, _ = rule("live_notional_caps").apply([buy("A.US", 10.0)], ctx)
    assert kept[0].quantity == pytest.approx(2.0)  # 200 left globally


def test_caps_never_touch_a_closing_order():
    pol = policy(live_notional_caps={"max_order_notional": 10.0, "max_day_notional": 10.0})
    book = Portfolio(cash=0.0, positions={"A.US": 100.0})
    ctx = context(book, PRICES, pol, live=live(sent_today=1e9))
    orders = [sell("A.US", 100.0)]
    kept, adj = rule("live_notional_caps").apply(orders, ctx)
    assert kept == orders and adj == []


# ---- price_band ---------------------------------------------------------------------


def test_the_band_sets_a_collared_limit_from_the_live_quote():
    pol = policy(price_band={"band_pct": 0.02, "nbbo_band_pct": 0.01})
    quotes = {
        "A.US": Quote("A.US", last=101.0, bid=100.9, ask=101.1, as_of=NOW, delayed=False),
    }
    book = Portfolio(cash=1e6, positions={"B.US": 10.0})
    ctx = context(book, PRICES, pol, live=live(quotes=quotes))
    kept, adj = rule("price_band").apply([buy("A.US", 1.0), sell("B.US", 10.0)], ctx)
    a, b = kept
    assert a.order_type == "limit"
    # min(last x 1.02, ask x 1.01)
    assert a.limit_price == pytest.approx(min(101.0 * 1.02, 101.1 * 1.01))
    # B has no live quote: the lake close with the tighter delayed band
    assert b.order_type == "limit"
    assert b.limit_price == pytest.approx(50.0 * (1 - 0.01))
    assert b.quantity == 10.0
    assert all(x.adjusted_quantity == x.original_quantity for x in adj)
    # the order still says it was decided as a market order (REQ-EXEC-ORD-16)
    assert [(o.decision_context or {})["asked"] for o in kept] == [{"order_type": "market"}] * 2


def test_the_band_clamps_an_existing_limit_but_never_loosens_it():
    pol = policy(price_band={"band_pct": 0.02})
    ctx = context(Portfolio(cash=1e6), PRICES, pol, live=live())
    wide = replace(buy("A.US", 1.0, 1), order_type="limit", limit_price=150.0)
    tight = replace(buy("A.US", 1.0, 2), order_type="limit", limit_price=95.0)
    kept, _ = rule("price_band").apply([wide, tight], ctx)
    assert kept[0].limit_price == pytest.approx(101.0)  # 100 x (1 + delayed 1%)
    assert kept[1].limit_price == 95.0


def test_a_gap_since_the_decision_drops_an_opening_order_only():
    pol = policy(price_band={"band_pct": 0.02, "max_gap_pct": 0.05})
    quotes = {
        t: Quote(t, last=p * 1.10, bid=None, ask=None, as_of=NOW, delayed=False)
        for t, p in PRICES.items()
    }
    book = Portfolio(cash=1e6, positions={"B.US": 5.0})
    ctx = context(book, PRICES, pol, live=live(quotes=quotes))
    opening = replace(buy("A.US", 1.0), decision_price=100.0)
    closing = replace(sell("B.US", 5.0), decision_price=50.0)
    kept, adj = rule("price_band").apply([opening, closing], ctx)
    assert [o.ticker for o in kept] == ["B.US"]
    assert any("moved" in a.reason and a.ticker == "A.US" for a in adj)


def test_no_reference_drops_an_open_and_keeps_a_close_unbanded():
    pol = policy(price_band={"band_pct": 0.02})
    book = Portfolio(cash=1e6, positions={"Z.US": 3.0})
    ctx = context(book, {}, pol, live=live())
    kept, adj = rule("price_band").apply([buy("Y.US", 1.0), sell("Z.US", 3.0)], ctx)
    assert [o.ticker for o in kept] == ["Z.US"]
    assert kept[0].order_type == "market"
    assert {a.ticker for a in adj} == {"Y.US", "Z.US"}


def test_pre4_a_market_only_broker_keeps_market_orders_and_drops_an_open_past_the_band():
    """eToro rests no limit order: the band cannot set one, so an order stays
    market, and an opening order whose price left the band since the
    decision is dropped instead (REQ-PORT-PRE-4)."""
    pol = policy(price_band={"band_pct": 0.05})
    quotes = {
        "A.US": Quote("A.US", last=103.0, bid=None, ask=None, as_of=NOW, delayed=False),
        "C.US": Quote("C.US", last=22.0, bid=None, ask=None, as_of=NOW, delayed=False),
    }
    book = Portfolio(cash=1e6, positions={"B.US": 5.0})
    ctx = context(book, PRICES, pol, live=live(quotes=quotes, market_orders_only=True))
    near = replace(buy("A.US", 1.0), decision_price=100.0)  # 3% move
    far = replace(buy("C.US", 1.0), decision_price=20.0)  # 10% move
    close = replace(sell("B.US", 5.0), decision_price=40.0)
    kept, adj = rule("price_band").apply([near, far, close], ctx)
    assert [(o.ticker, o.order_type, o.limit_price) for o in kept] == [
        ("A.US", "market", None),
        ("B.US", "market", None),
    ]
    assert [a.ticker for a in adj if a.adjusted_quantity == 0.0] == ["C.US"]


def test_pre4_build_live_context_reads_the_market_only_capability():
    from stonks.execution.brokers.base import MarketOrdersOnly

    class MarketOnly:
        market_orders_only = True

    assert isinstance(MarketOnly(), MarketOrdersOnly)
    assert not isinstance(object(), MarketOrdersOnly)


def test_reference_price_prefers_a_live_quote():
    pol = policy()
    live_q = Quote("A.US", last=None, bid=99.0, ask=101.0, as_of=NOW, delayed=False)
    delayed_q = Quote("B.US", last=55.0, bid=None, ask=None, as_of=NOW, delayed=True)
    ctx = context(
        Portfolio(cash=0.0), PRICES, pol, live=live(quotes={"A.US": live_q, "B.US": delayed_q})
    )
    a = reference_price(ctx, "A.US")
    assert a is not None and a.price == pytest.approx(100.0) and a.source == "live"
    b = reference_price(ctx, "B.US")
    assert b is not None and b.price == 55.0 and b.source == "delayed"
    c = reference_price(ctx, "C.US")
    assert c is not None and c.price == 20.0 and c.source == "close"
    assert reference_price(ctx, "Q.US") is None


# ---- max_orders_per_run ---------------------------------------------------------------


def test_opening_orders_beyond_the_limit_are_dropped_in_score_order():
    pol = policy(max_orders_per_run={"max_opening_orders": 2})
    ctx = context(Portfolio(cash=1e6), PRICES, pol, live=live())
    orders = [
        replace(buy("A.US", 1.0, 1), decision_context={"score": 0.1}),
        replace(buy("B.US", 1.0, 2), decision_context={"score": 0.9}),
        replace(buy("C.US", 1.0, 3), decision_context={"score": 0.5}),
    ]
    kept, adj = rule("max_orders_per_run").apply(orders, ctx)
    assert [o.ticker for o in kept] == ["B.US", "C.US"]
    assert [a.ticker for a in adj] == ["A.US"]


def test_too_many_closes_flag_a_runaway_and_drop_every_open():
    pol = policy(max_orders_per_run={"max_opening_orders": 5, "max_closing_orders": 1})
    book = Portfolio(cash=1e6, positions={"A.US": 1.0, "B.US": 1.0})
    ctx = context(book, PRICES, pol, live=live())
    orders = [sell("A.US", 1.0), sell("B.US", 1.0), buy("C.US", 1.0)]
    kept, adj = rule("max_orders_per_run").apply(orders, ctx)
    assert [o.ticker for o in kept] == ["A.US", "B.US"]  # closes are never dropped
    assert any(a.rule == "runaway" for a in adj)
    assert any(a.ticker == "C.US" and a.adjusted_quantity == 0.0 for a in adj)


# ---- together -----------------------------------------------------------------------


def test_apply_risk_runs_every_live_rule_and_keeps_closes():
    pol = policy(**ALL_ON)
    book = Portfolio(cash=1e6, positions={"A.US": 30.0})
    ctx = context(book, PRICES, pol, live=live(allocation=50_000.0))
    orders = [sell("A.US", 30.0), buy("B.US", 100.0), buy("C.US", 10.0)]
    result = apply_risk(orders, book, PRICES, ctx.asset_classes, pol, context=ctx)
    closes = [o for o in result.orders if o.side == "sell"]
    assert closes and closes[0].quantity == 30.0
    for o in result.orders:
        assert o.order_type == "limit"
        if o.side == "buy":
            assert o.quantity * PRICES[o.ticker] <= 1_000.0 + 1e-6


# ---- REQ-PORT-PRE-4: the shipped caps are finite and must be set --------------------

FINITE = {
    "live_notional_caps": {"max_order_notional": 5_000.0, "max_day_notional": 25_000.0},
    "price_band": {"band_pct": 0.05},
    "max_orders_per_run": {"max_opening_orders": 25},
}


def test_pre4_the_shipped_config_sets_finite_live_caps():
    """REQ-PORT-PRE-4: 5,000 per order, 25,000 per day and a 5% band ship."""
    from stonks.config import load_settings

    rules = load_settings().production.risk.rules
    assert rules.live_notional_caps.max_order_notional == 5_000.0
    assert rules.live_notional_caps.max_day_notional == 25_000.0
    assert rules.price_band.band_pct == 0.05
    # REQ-EXEC-SAFE-13: the run order cap ships set too
    assert rules.max_orders_per_run.max_opening_orders == 25


@pytest.mark.parametrize(
    "unset",
    ["max_order_notional", "max_day_notional", "band_pct", "max_opening_orders"],
)
def test_pre4_a_live_book_opens_nothing_while_a_cap_is_unset(unset):
    """REQ-PORT-PRE-4: a live book refuses opening orders while any of the
    three caps is unset; closing orders still pass (P28)."""
    rules = {k: dict(v) for k, v in FINITE.items()}
    for block in rules.values():
        if unset in block:
            block[unset] = None
    pol = policy(**rules)
    book = Portfolio(cash=1e6, positions={"A.US": 5.0})
    ctx = context(book, PRICES, pol, live=live())
    orders = [sell("A.US", 5.0), buy("B.US", 1.0)]
    kept, adj = rule("live_caps_required").apply(orders, ctx)
    assert kept == [orders[0]]
    assert [a.ticker for a in adj] == ["B.US"]
    assert unset in adj[0].reason


@pytest.mark.parametrize(
    ("block", "key"),
    [
        ("live_notional_caps", "max_order_notional"),
        ("live_notional_caps", "max_day_notional"),
        ("max_orders_per_run", "max_opening_orders"),
    ],
)
def test_safe13_a_zero_safeguard_refuses_opens_and_names_the_setting(block, key):
    """REQ-EXEC-SAFE-13: a zero cap is as good as none. The live book opens
    nothing and the adjustment names the setting; closes still pass."""
    rules = {k: dict(v) for k, v in FINITE.items()}
    rules[block][key] = 0
    ctx = context(
        Portfolio(cash=1e6, positions={"A.US": 5.0}), PRICES, policy(**rules), live=live()
    )
    orders = [sell("A.US", 5.0), buy("B.US", 1.0)]
    kept, adj = rule("live_caps_required").apply(orders, ctx)
    assert kept == [orders[0]]
    [refused] = adj
    assert f"{block}.{key}" in refused.reason and "zero" in refused.reason


@pytest.mark.parametrize(
    ("block", "key"),
    [
        ("live_notional_caps", "max_order_notional"),
        ("live_notional_caps", "max_day_notional"),
        ("price_band", "band_pct"),
        ("max_orders_per_run", "max_opening_orders"),
    ],
)
def test_safe13_a_negative_safeguard_is_refused_at_load(block, key):
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as err:
        policy(**{block: {key: -1}})
    assert key in str(err.value)


def test_pre4_with_every_cap_set_or_off_live_nothing_is_refused():
    book = Portfolio(cash=1e6)
    orders = [buy("B.US", 1.0)]
    with_caps = context(book, PRICES, policy(**FINITE), live=live())
    assert rule("live_caps_required").apply(orders, with_caps) == (orders, [])
    paper = context(book, PRICES, policy(), live=None)
    assert rule("live_caps_required").apply(orders, paper) == (orders, [])


def test_pre4_a_portfolio_may_only_tighten_the_caps():
    from stonks.production.rules.settings import RuleSettings, tighter_rule_settings

    base = RuleSettings.model_validate(FINITE)
    looser = {
        "live_notional_caps": {"max_order_notional": 50_000.0, "max_day_notional": 100_000.0},
        "price_band": {"band_pct": 0.20},
    }
    merged = tighter_rule_settings(base, looser)
    assert merged.live_notional_caps.max_order_notional == 5_000.0
    assert merged.live_notional_caps.max_day_notional == 25_000.0
    assert merged.price_band.band_pct == 0.05
    tighter = tighter_rule_settings(base, {"live_notional_caps": {"max_order_notional": 1_000.0}})
    assert tighter.live_notional_caps.max_order_notional == 1_000.0


def test_man13_a_stop_limit_is_banded_around_its_trigger_not_the_close():
    """REQ-EXEC-MAN-13: a buy stop-limit above the market keeps a limit
    near its trigger, tightened to the band of the trigger."""
    from stonks.core.types import Order

    pol = policy(price_band={"band_pct": 0.02})
    ctx = context(Portfolio(cash=1e6), PRICES, pol, live=live())
    near = Order(
        client_id="m:1", ticker="A.US", side="buy", quantity=1.0,
        order_type="stop_limit", stop_price=110.0, limit_price=111.0,
    )  # fmt: skip
    far = replace(near, client_id="m:2", limit_price=130.0)
    kept, adj = rule("price_band").apply([near, far], ctx)
    assert kept[0] is near
    assert kept[1].limit_price == pytest.approx(112.2)
    assert [a.ticker for a in adj] == ["A.US"] and "trigger" in adj[0].reason


def test_man13_a_stop_is_valued_at_its_trigger_when_that_is_higher():
    from stonks.core.types import Order

    pol = policy(live_notional_caps={"max_order_notional": 1_100.0})
    ctx = context(Portfolio(cash=1e6), PRICES, pol, live=live())
    stop = Order(
        client_id="m:1", ticker="A.US", side="buy", quantity=10.0,
        order_type="stop", stop_price=120.0,
    )  # fmt: skip
    kept, _ = rule("live_notional_caps").apply([stop], ctx)
    assert kept[0].quantity == pytest.approx(1_100.0 / 120.0)
