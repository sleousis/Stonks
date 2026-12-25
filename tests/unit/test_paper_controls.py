"""A paper book runs the same notional caps, share cap and price band as a
book at a broker (REQ-PORT-PRE-9). Backtests and model books do not."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.config import ProductionConfig
from stonks.core.types import Portfolio
from stonks.production.live.paper_controls import PaperControls, paper_controls
from stonks.production.rules import registered_rules
from stonks.production.tick import TickSettings
from tests.fixtures.risk_rules import buy, context, policy, sell

PRICES = {"A.US": 100.0, "P.US": 0.5}
POLICY = policy(
    live_notional_caps={"max_order_notional": 1_000.0, "max_day_notional": 1_500.0},
    price_band={"band_pct": 0.02, "delayed_band_pct": 0.01},
)


def _rule(name: str):
    return next(r for r in registered_rules() if r.name == name)


def _ctx(portfolio=None, **kw):
    kw.setdefault("paper", PaperControls(portfolio_id="pf"))
    return context(portfolio or Portfolio(cash=1e6), PRICES, POLICY, **kw)


def test_the_notional_caps_clip_a_paper_order_per_order_and_per_day():
    orders = [buy("A.US", 50.0, 1), buy("A.US", 50.0, 2), buy("A.US", 50.0, 3)]
    kept, adj = _rule("live_notional_caps").apply(orders, _ctx())
    assert [o.quantity for o in kept] == pytest.approx([10.0, 5.0])
    assert len(adj) == 3
    sent = _ctx(paper=PaperControls(portfolio_id="pf", sent_today=1_200.0))
    kept, _ = _rule("live_notional_caps").apply(orders[:1], sent)
    assert kept[0].quantity == pytest.approx(3.0)


def test_the_share_cap_acts_on_a_paper_book():
    kept, adj = _rule("live_share_caps").apply([buy("P.US", 5_000.0)], _ctx())
    assert kept[0].quantity == 1_000.0 and adj[0].rule == "live_share_caps"


def test_the_price_band_limits_a_paper_order_around_the_last_close():
    kept, _ = _rule("price_band").apply([buy("A.US", 1.0)], _ctx())
    assert kept[0].order_type == "limit"
    assert kept[0].limit_price == pytest.approx(101.0)


@pytest.mark.parametrize("name", ["live_notional_caps", "live_share_caps", "price_band"])
def test_a_paper_close_is_never_dropped_or_clipped(name):
    held = Portfolio(cash=0.0, positions={"P.US": 9_000.0})
    kept, _ = _rule(name).apply([sell("P.US", 9_000.0)], _ctx(held))
    assert [o.quantity for o in kept] == [9_000.0]


def test_the_rules_that_need_an_account_leave_a_paper_book_alone():
    pol = policy(capital_ramp={"enabled": True}, max_orders_per_run={"max_opening_orders": 1})
    orders = [buy("A.US", 1.0, 1), buy("A.US", 1.0, 2)]
    ctx = context(Portfolio(cash=1e6), PRICES, pol, paper=PaperControls(portfolio_id="pf"))
    for name in ("capital_ramp", "max_orders_per_run"):
        assert _rule(name).apply(orders, ctx) == (orders, [])


def test_the_controls_read_what_was_sent_today(state):
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at, updated_at,"
        " decision_price, portfolio_id, state) VALUES ('a', 'A.US', 'buy', 10, 'market',"
        " 'pending', '2026-03-20T10:00:00+00:00', '2026-03-20T10:00:00+00:00', 20, 'pf_default', 'submitted')"
    )
    got = paper_controls(state, "pf_default", date(2026, 3, 20))
    assert (got.sent_today, got.sent_today_user, got.sent_today_global) == (200.0, 200.0, 200.0)
    assert paper_controls(state, "pf_default", date(2026, 3, 21)).sent_today == 0.0


def test_todays_orders_that_cannot_be_read_leave_no_room():
    ctx = _ctx(paper=paper_controls(object(), "pf", date(2026, 3, 20)))  # type: ignore[arg-type]
    kept, adj = _rule("live_notional_caps").apply([buy("A.US", 1.0)], ctx)
    assert kept == [] and "could not be read" in adj[0].reason


def test_the_shipped_settings_turn_it_on():
    assert ProductionConfig().paper_controls is True
    assert TickSettings(universe=[]).paper_controls is False
