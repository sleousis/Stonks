"""Buy and hold of the underlyings beside an options backtest (REQ-ADV-OPTBT-11, P15)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.options.benchmark import buy_and_hold

D1, D2, D3 = date(2026, 1, 5), date(2026, 1, 6), date(2026, 1, 7)


def test_one_underlying_is_its_own_price_path_from_the_starting_cash():
    curve = buy_and_hold({"A": {D1: 100.0, D2: 110.0, D3: 99.0}}, ["A"], [D1, D2, D3], 1000.0)
    assert curve == pytest.approx([1000.0, 1100.0, 990.0])


def test_several_underlyings_split_the_cash_evenly_and_carry_a_missing_day():
    closes = {"A": {D1: 100.0, D2: 110.0, D3: 121.0}, "B": {D1: 50.0, D3: 40.0}}
    curve = buy_and_hold(closes, ["A", "B"], [D1, D2, D3], 1000.0)
    # A: 500 -> 550 -> 605. B: 500, the same on the day with no price, then 400.
    assert curve == pytest.approx([1000.0, 1050.0, 1005.0])


def test_a_share_waits_in_cash_until_its_underlying_has_a_price():
    closes = {"A": {D1: 100.0, D2: 100.0, D3: 100.0}, "B": {D2: 10.0, D3: 20.0}}
    curve = buy_and_hold(closes, ["A", "B"], [D1, D2, D3], 1000.0)
    assert curve == pytest.approx([1000.0, 1000.0, 1500.0])


def test_prices_before_the_window_are_not_used_to_buy():
    closes = {"A": {date(2025, 12, 31): 50.0, D1: 100.0, D2: 200.0}}
    assert buy_and_hold(closes, ["A"], [D1, D2], 100.0) == pytest.approx([100.0, 200.0])


def test_nothing_to_hold_gives_none():
    assert buy_and_hold({"A": {}}, ["A"], [D1, D2], 1000.0) is None
    assert buy_and_hold({"A": {D1: 1.0}}, ["A"], [], 1000.0) is None
