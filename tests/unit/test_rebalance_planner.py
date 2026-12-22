"""The rebalancing planner (roadmap 23.16): whole shares, sells first, buys
cut to the cash, costs, turnover and a tax preview."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.backtest.costs import AssetClassCosts, CostModelSettings, FixedCostModel
from stonks.portfolio.planner import PlanError, plan_rebalance, tax_preview
from stonks.tax.lots import OpenLot

DAY = date(2026, 9, 28)


def lot(qty: float, per_share: float, acquired: date) -> OpenLot:
    return OpenLot(ticker="A", kind="long", quantity=qty, acquired=acquired, per_share=per_share,
                   wash_sale_adjustment=0.0, currency="USD", open_fill_id=1)  # fmt: skip


def test_from_cash_to_targets_in_whole_shares():
    plan = plan_rebalance(as_of=DAY, cash=10_000, positions={}, prices={"A": 33.0, "B": 70.0},
                          targets={"A": 0.5, "B": 0.5})  # fmt: skip
    trades = {line.ticker: (line.side, line.quantity) for line in plan.trades}
    assert trades == {"A": ("buy", 151.0), "B": ("buy", 71.0)}
    assert plan.turnover == pytest.approx((151 * 33 + 71 * 70) / 10_000)
    assert plan.cash_after == pytest.approx(10_000 - 151 * 33 - 71 * 70)
    assert plan.total_cost == 0
    assert plan.max_drift_after < 0.01


def test_a_held_ticker_not_targeted_is_sold_in_full_and_sells_come_first():
    plan = plan_rebalance(as_of=DAY, cash=0, positions={"A": 10.5, "B": 5},
                          prices={"A": 100.0, "B": 100.0}, targets={"B": 1.0})  # fmt: skip
    first, second = plan.trades
    assert (first.ticker, first.side, first.quantity) == ("A", "sell", 10.5)
    assert (second.ticker, second.side, second.quantity) == ("B", "buy", 10.0)


def test_buys_are_cut_to_fit_the_cash_after_costs():
    costs = FixedCostModel(fee_per_trade=5.0)
    plan = plan_rebalance(as_of=DAY, cash=1_000, positions={}, prices={"A": 100.0},
                          targets={"A": 1.0}, cost_model=costs)  # fmt: skip
    [line] = plan.trades
    assert line.quantity == 9  # 10 shares plus the fee do not fit
    assert line.cost == pytest.approx(5.0)
    assert line.cost_bps == pytest.approx(5.0 / 900 * 10_000)
    assert plan.cash_after == pytest.approx(1_000 - 900 - 5)
    assert "cut" in plan.notes[0]


def test_small_trades_and_dear_shares_are_skipped_with_a_reason():
    plan = plan_rebalance(as_of=DAY, cash=1_000, positions={"A": 5}, prices={"A": 100.0, "B": 2_000.0},
                          targets={"A": 0.52, "B": 0.4}, min_trade_value=250)  # fmt: skip
    by = {line.ticker: line for line in plan.lines}
    assert by["A"].skipped == "below_min_trade"
    assert by["B"].skipped == "below_one_share"
    assert plan.trades == ()


def test_a_ticker_without_a_price_is_left_alone():
    plan = plan_rebalance(as_of=DAY, cash=1_000, positions={"X": 3}, prices={},
                          targets={})  # fmt: skip
    [line] = plan.lines
    assert line.skipped == "no_price" and not line.trades
    assert "no price for X" in plan.notes[0]


def test_asset_class_costs_are_in_the_plan():
    model = CostModelSettings(default=AssetClassCosts(half_spread_bps=10.0)).build()
    plan = plan_rebalance(as_of=DAY, cash=10_000, positions={}, prices={"A": 100.0},
                          targets={"A": 0.5}, cost_model=model)  # fmt: skip
    [line] = plan.trades
    assert line.cost_bps == pytest.approx(10.0)


@pytest.mark.parametrize(
    "targets",
    [{"A": -0.1}, {"A": 0.7, "B": 0.5}, {"A": float("nan")}],
)
def test_bad_targets_are_refused(targets):
    with pytest.raises(PlanError):
        plan_rebalance(as_of=DAY, cash=1_000, positions={}, prices={"A": 1.0, "B": 1.0},
                       targets=targets)  # fmt: skip


def test_short_books_and_empty_books_are_refused():
    with pytest.raises(PlanError, match="short"):
        plan_rebalance(as_of=DAY, cash=1_000, positions={"A": -1}, prices={"A": 1.0}, targets={})
    with pytest.raises(PlanError, match="no value"):
        plan_rebalance(as_of=DAY, cash=0, positions={}, prices={}, targets={})


def test_tax_preview_closes_the_oldest_lots_first():
    lots = [lot(5, 50.0, date(2025, 1, 2)), lot(10, 90.0, date(2026, 6, 1))]
    preview = tax_preview(lots, 8, 100.0, DAY, {"short": 0.3, "long": 0.15})
    assert [s.quantity for s in preview.lots] == [5, 3]
    assert [s.holding_period for s in preview.lots] == ["long", "short"]
    assert preview.long_term_gain == pytest.approx(250.0)
    assert preview.short_term_gain == pytest.approx(30.0)
    assert preview.estimated_tax == pytest.approx(250 * 0.15 + 30 * 0.3)
    assert tax_preview(lots, 1, 100.0, DAY).estimated_tax is None


def test_a_sell_line_carries_its_tax_preview():
    plan = plan_rebalance(as_of=DAY, cash=0, positions={"A": 10}, prices={"A": 100.0},
                          targets={}, lots={"A": [lot(10, 80.0, date(2026, 1, 5))]},
                          tax_rates={"short": 0.25, "long": 0.1})  # fmt: skip
    [line] = plan.trades
    assert line.tax is not None and line.tax.gain == pytest.approx(200.0)
    assert plan.tax_total == pytest.approx(50.0)


# ---- lots per asset class (the book's lot rule) ---------------------------------------


def _rule(profile: str):
    from stonks.portfolio.lots import LotSettings

    return LotSettings().rule(profile)


def test_a_positive_target_never_becomes_a_full_exit():
    """1.2 BTC with half the book as its target keeps a position: crypto is
    fractional under whole_shares, so the plan sells to the target."""
    plan = plan_rebalance(as_of=DAY, cash=0, positions={"BTC": 1.2}, prices={"BTC": 1_000.0},
                          targets={"BTC": 0.5}, asset_classes={"BTC": "crypto"},
                          lot_rule=_rule("whole_shares"))  # fmt: skip
    [line] = plan.trades
    assert (line.side, line.quantity) == ("sell", pytest.approx(0.6))
    assert line.target_quantity == pytest.approx(0.6)


def test_a_positive_target_that_rounds_to_no_lot_keeps_the_holding():
    """Whole lots everywhere: 1.2 coins with a 0.5 target floor to no coin.
    The plan keeps the holding and says why, it never sells it all."""
    plan = plan_rebalance(as_of=DAY, cash=0, positions={"BTC": 1.2}, prices={"BTC": 1_000.0},
                          targets={"BTC": 0.5}, asset_classes={"BTC": "crypto"},
                          lot_rule=_rule("whole"))  # fmt: skip
    [line] = plan.lines
    assert plan.trades == ()
    assert line.skipped == "below_one_share"


def test_a_crypto_buy_below_one_coin_is_planned():
    plan = plan_rebalance(as_of=DAY, cash=5_000, positions={}, prices={"BTC": 60_000.0},
                          targets={"BTC": 0.5}, asset_classes={"BTC": "crypto"},
                          lot_rule=_rule("whole_shares"))  # fmt: skip
    [line] = plan.trades
    assert (line.side, line.quantity) == ("buy", pytest.approx(2_500 / 60_000))
    assert plan.cash_after == pytest.approx(2_500)


def test_fractional_buys_are_cut_to_fit_the_cash():
    costs = FixedCostModel(fee_per_trade=5.0)
    plan = plan_rebalance(as_of=DAY, cash=1_000, positions={}, prices={"A": 100.0},
                          targets={"A": 1.0}, cost_model=costs,
                          lot_rule=_rule("fractional"))  # fmt: skip
    [line] = plan.trades
    assert line.quantity == pytest.approx(9.95, abs=1e-6)
    assert plan.cash_after >= -1e-9


def test_whole_lot_cuts_take_big_steps():
    """A large shortfall is cut in one step, not one share at a time."""
    costs = FixedCostModel(fee_per_trade=50_000.0)
    plan = plan_rebalance(as_of=DAY, cash=1_000_000, positions={}, prices={"A": 0.01},
                          targets={"A": 1.0}, cost_model=costs)  # fmt: skip
    [line] = plan.trades
    assert line.quantity * 0.01 + 50_000 <= 1_000_000 + 1e-6
    assert line.quantity > 90_000_000


def test_a_board_lot_rounds_the_target_down():
    from stonks.portfolio.lots import LotSettings

    rule = LotSettings(lot_sizes={"J": 100.0}).rule("whole_shares")
    plan = plan_rebalance(as_of=DAY, cash=100_000, positions={}, prices={"J": 30.0},
                          targets={"J": 0.5}, lot_rule=rule)  # fmt: skip
    [line] = plan.trades
    assert line.quantity == 1_600  # 1,666 shares round down to 16 lots of 100


def test_a_tiny_positive_target_keeps_one_lot_of_a_large_holding():
    plan = plan_rebalance(as_of=DAY, cash=0, positions={"A": 50}, prices={"A": 100.0},
                          targets={"A": 0.001})  # fmt: skip
    [line] = plan.trades
    assert (line.side, line.quantity) == ("sell", 49.0)
