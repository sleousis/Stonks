"""A fractional holding made outside Stonks at a whole-shares broker
(REQ-LEAD-BUY-10): exact quantity, no drift, and the part below one share
named so the person sells it at the broker."""

from __future__ import annotations

import pytest

from stonks.execution.drift import fractions_below_one, position_drift


@pytest.mark.parametrize("allow_manual", [True, False])
def test_a_fraction_beside_stonks_whole_shares_is_never_drift(allow_manual: bool):
    items, external = position_drift(
        {"VWCE.DE": 3.0},
        {"VWCE.DE": 3.4167},
        allow_manual=allow_manual,
        whole_shares=frozenset({"VWCE.DE"}),
    )
    assert items == []
    assert external == {"VWCE.DE": pytest.approx(0.4167)}


@pytest.mark.parametrize("allow_manual", [True, False])
def test_a_fraction_alone_is_external_with_its_exact_quantity(allow_manual: bool):
    items, external = position_drift(
        {}, {"VWCE.DE": 0.8312}, allow_manual=allow_manual, whole_shares=frozenset({"VWCE.DE"})
    )
    assert items == []
    assert external == {"VWCE.DE": 0.8312}


def test_with_manual_trades_off_a_whole_extra_share_is_still_drift():
    items, _ = position_drift(
        {"VWCE.DE": 3.0}, {"VWCE.DE": 4.25}, allow_manual=False, whole_shares=frozenset({"VWCE.DE"})
    )
    assert [(i.kind, i.key) for i in items] == [("position_qty", "VWCE.DE")]


def test_fewer_shares_than_stonks_owns_stays_drift_at_a_whole_shares_broker():
    items, _ = position_drift(
        {"VWCE.DE": 3.0}, {"VWCE.DE": 2.6}, allow_manual=True, whole_shares=frozenset({"VWCE.DE"})
    )
    assert [(i.kind, i.key) for i in items] == [("position_qty", "VWCE.DE")]


def test_a_broker_that_takes_fractions_keeps_the_strict_comparison():
    items, _ = position_drift({"VWCE.DE": 3.0}, {"VWCE.DE": 3.4}, allow_manual=False)
    assert [(i.kind, i.key) for i in items] == [("position_qty", "VWCE.DE")]


def test_stonks_own_fraction_is_never_trimmed():
    # a book that holds a fraction itself (a broker that took it) compares as is
    items, external = position_drift(
        {"VWCE.DE": 2.5}, {"VWCE.DE": 2.5}, allow_manual=False, whole_shares=frozenset({"VWCE.DE"})
    )
    assert items == [] and external == {}


def test_the_part_below_one_share_is_named_per_ticker():
    held = {"VWCE.DE": 3.4167, "AAPL.US": 10.0, "MSFT.US": 0.25, "TSLA.US": -1.5}
    whole = frozenset({"VWCE.DE", "AAPL.US", "MSFT.US", "TSLA.US"})
    assert fractions_below_one(held, whole) == {
        "VWCE.DE": pytest.approx(0.4167),
        "MSFT.US": pytest.approx(0.25),
        "TSLA.US": pytest.approx(-0.5),
    }


def test_no_fraction_is_named_where_the_broker_sells_fractions():
    assert fractions_below_one({"VWCE.DE": 3.4167}, frozenset()) == {}
