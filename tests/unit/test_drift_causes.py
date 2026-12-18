"""What a drift item is worth and its likeliest cause (REQ-EXEC-REC-13)."""

from __future__ import annotations

import pytest

from stonks.execution.drift import DriftItem, rules_drift
from stonks.execution.drift_causes import DriftEvidence, OpenQuantity, with_causes


def position(ours: float, broker: float, kind="position_qty") -> DriftItem:
    return DriftItem(kind=kind, key="AAPL.US", ours=ours, broker=broker, material=True,
                     ticker="AAPL.US")  # fmt: skip


def explain(item: DriftItem, **evidence) -> DriftItem:
    [out] = with_causes([item], DriftEvidence(**evidence))
    return out


def test_difference_is_the_broker_less_stonks():
    assert position(10, 7).difference == -3
    assert DriftItem("unknown_order", "x", None, 5.0, True).difference == 5
    assert DriftItem("statement_extra_execution", "x", 5.0, None, True).difference == -5
    assert DriftItem("order_state", "x", "filled", "working", True).difference is None
    assert DriftItem("unknown_execution", "x", None, None, True).difference is None


def test_a_gap_an_open_order_covers_is_a_pending_fill():
    sells = [OpenQuantity("MSFT.US", -9), OpenQuantity("AAPL.US", -4)]
    assert explain(position(10, 7), open_orders=sells).cause == "pending_fill"
    assert explain(position(10, 3), open_orders=sells).cause == "external_trade"  # too big
    buys = [OpenQuantity("AAPL.US", 4)]
    assert explain(position(10, 7), open_orders=buys).cause == "external_trade"  # other way


@pytest.mark.parametrize(
    ("ours", "broker", "known", "cause"),
    [
        (10, 40, [], "corporate_action"),  # 4 for 1, not in the lake yet
        (100, 10, [], "corporate_action"),  # 1 for 10
        (10, 5, [], "external_trade"),  # half is more often a sale
        (10, 5, [0.5], "corporate_action"),  # unless the lake knows the split
        (20, 10, [2.0], "corporate_action"),  # the broker has not applied it yet
        (10, 15, [1.5], "corporate_action"),
        (10, 7, [], "external_trade"),
        (10, 0, [], "external_trade"),
        (10, -10, [], "external_trade"),
    ],
)
def test_split_ratios_point_to_a_corporate_action(ours, broker, known, cause):
    assert explain(position(ours, broker), splits={"AAPL.US": known}).cause == cause


def test_other_kinds():
    def cause(kind, **kw):
        return explain(DriftItem(kind, "k", None, 1.0, True, **kw)).cause

    assert cause("unknown_order", hand_placed=True) == "external_trade"
    assert cause("unknown_order") is None  # a reference like ours: a person must look
    assert cause("missing_order") == "pending_fill"
    assert cause("cash") == "cash_movement"
    assert cause("commission_missing") == "late_report"
    assert cause("stuck_order") is None


def test_value_is_the_gap_at_the_last_price():
    assert explain(position(10, 7), prices={"AAPL.US": 200.0}).value == pytest.approx(600)
    assert explain(position(10, 7)).value is None  # no price: say nothing
    cash = DriftItem("cash", "USD", ours=-2001.0, broker=-2500.0, material=False)
    assert explain(cash).value == pytest.approx(499)


def test_items_round_trip_with_their_cause():
    item = explain(position(10, 7), prices={"AAPL.US": 200.0})
    assert DriftItem.from_dict(item.to_dict()) == item


def test_rules_drift_reports_the_stricter_number():
    """REQ-EXEC-REC-9."""
    [cash, trades] = rules_drift(
        "USD", settled_cash=(1000.0, 900.0), day_trades=(1, 2), tolerance=1.0
    )
    assert (cash.kind, cash.key, cash.ours, cash.broker, cash.material) == (
        "rules_mismatch", "settled_cash", 1000.0, 900.0, False)  # fmt: skip
    assert "900.00" in cash.detail
    assert (trades.key, trades.ours, trades.broker) == ("day_trades", 1, 2)
    assert trades.detail.endswith("the higher one, 2")
    assert rules_drift("USD", settled_cash=(1000.0, 999.5), day_trades=(1, 1), tolerance=1) == []
    assert rules_drift("USD", settled_cash=None, day_trades=None, tolerance=1) == []
