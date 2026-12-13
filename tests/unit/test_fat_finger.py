"""REQ-PORT-PRE-14: the fat-finger confirmation. A manual opening order
above 10% of the portfolio's equity, or more than 5 times the trader's
median manual order, needs a second typed confirmation of its amount."""

from __future__ import annotations

import pytest

from stonks.production.fat_finger import FatFingerSettings, confirms, large_order

ON = FatFingerSettings()


def test_the_defaults_are_the_owners_numbers():
    assert (ON.equity_share, ON.median_multiple, ON.min_history) == (0.10, 5.0, 5)


def test_an_order_above_ten_percent_of_equity_is_large():
    big = large_order(1_001.0, equity=10_000.0, history=[], settings=ON)
    assert big is not None
    assert big.notional == 1_001.0
    assert any("10% of the portfolio" in r for r in big.reasons)
    assert large_order(1_000.0, equity=10_000.0, history=[], settings=ON) is None


def test_five_times_the_median_order_is_large_once_there_is_a_history():
    history = [100.0, 120.0, 80.0, 110.0, 90.0]  # median 100
    big = large_order(501.0, equity=1e9, history=history, settings=ON)
    assert big is not None and big.median == 100.0
    assert any("5 times" in r for r in big.reasons)
    assert large_order(500.0, equity=1e9, history=history, settings=ON) is None
    # fewer than min_history orders: no median to compare with
    assert large_order(5_000.0, equity=1e9, history=history[:4], settings=ON) is None


def test_no_equity_skips_the_equity_test():
    assert large_order(1e6, equity=0.0, history=[], settings=ON) is None


def test_each_test_can_be_turned_off():
    off = FatFingerSettings(equity_share=None, median_multiple=None)
    assert large_order(1e9, equity=1.0, history=[1.0] * 10, settings=off) is None


@pytest.mark.parametrize(
    ("typed", "ok"),
    [(12_345.0, True), (12_344.0, True), (12_400.0, True), (12_000.0, False), (None, False)],
)
def test_the_typed_amount_must_match_the_order(typed, ok):
    assert confirms(typed, 12_345.4) is ok


# ---- REQ-EXEC-MAN-14: the size in shares --------------------------------------------


def test_man14_an_order_above_the_share_level_is_large_and_names_the_size():
    big = large_order(10.0, equity=1e9, history=[], settings=ON, quantity=501.0)
    assert big is not None and big.quantity == 501.0
    assert any("501 shares" in r and "500" in r for r in big.reasons)
    assert large_order(10.0, equity=1e9, history=[], settings=ON, quantity=500.0) is None


def test_man14_far_more_shares_than_usual_is_large():
    shares = [100.0, 120.0, 80.0, 110.0, 90.0]  # median 100
    big = large_order(
        10.0, equity=1e9, history=[], settings=ON, quantity=450.0, quantity_history=shares
    )
    assert big is None  # 4.5 times: below 5
    big = large_order(
        10.0, equity=1e9, history=[], settings=ON, quantity=501.0, quantity_history=shares
    )
    assert big is not None
    assert any("501 shares" in r and "usual 100" in r for r in big.reasons)
    # too short a history: no usual size yet
    assert (
        large_order(
            10.0,
            equity=1e9,
            history=[],
            settings=FatFingerSettings(max_shares=None),
            quantity=5_000.0,
            quantity_history=shares[:4],
        )
        is None
    )


def test_man14_the_share_tests_can_be_turned_off():
    off = FatFingerSettings(equity_share=None, median_multiple=None, max_shares=None)
    assert large_order(1.0, equity=1.0, history=[], settings=off, quantity=1e9) is None
    assert ON.max_shares == 500.0
