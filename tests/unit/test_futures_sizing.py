"""Futures sized by full contract value with a 20% gap check
(REQ-LEAD-FUT-3)."""

from __future__ import annotations

import pytest

from stonks.futures.settings import FuturesSettings
from stonks.futures.sizing import FuturesTarget, gap_check, size_book
from tests.unit.futures_fixtures import contract


def test_a_weight_is_full_contract_value_not_margin() -> None:
    c = contract("ESH25")  # 5 per point: one contract at 5,000 is worth 25,000
    sized = size_book([FuturesTarget(c, 5_000.0, 0.5)], 100_000.0)
    assert sized.contracts == {"ESH25": 2}
    assert sized.check.gross == 50_000.0


def test_rounding_goes_toward_zero_for_shorts_too() -> None:
    c = contract("ESH25")
    sized = size_book([FuturesTarget(c, 5_000.0, -0.9)], 100_000.0)
    assert sized.contracts == {"ESH25": -3}


def test_the_total_stays_at_or_below_the_book_value_by_default() -> None:
    a, b = contract("ESH25"), contract("ESM25")
    targets = [FuturesTarget(a, 5_000.0, 0.8), FuturesTarget(b, 5_000.0, 0.8)]
    sized = size_book(targets, 100_000.0)
    assert sized.check.gross <= 100_000.0
    assert sum(abs(q) for q in sized.contracts.values()) == 4
    assert any("at or below 100%" in n for n in sized.notes)


def test_settings_refuse_leverage_above_one() -> None:
    with pytest.raises(ValueError):
        FuturesSettings(max_gross=1.5)
    with pytest.raises(ValueError):
        FuturesSettings(gap=0.1)


def test_a_20_percent_gap_must_leave_cash_above_the_exchange_margin() -> None:
    # 4 contracts (100,000 of value) lose 20,000 in a 20% gap, leaving
    # 80,000. At 22,000 of margin a contract they need 88,000, so the book
    # is cut to 3: 85,000 left against 66,000.
    c = contract("ESH25", initial_margin=22_000.0)
    sized = size_book([FuturesTarget(c, 5_000.0, 1.0)], 100_000.0)
    q = sized.contracts["ESH25"]
    assert q == 3
    check = sized.check
    assert check.cash_after_gap > check.margin
    assert check.gap_loss == pytest.approx(0.2 * 3 * 25_000.0)
    assert any("gap" in n for n in sized.notes)


def test_a_contract_without_a_known_margin_is_not_opened() -> None:
    c = contract("ESH25", initial_margin=None)
    sized = size_book([FuturesTarget(c, 5_000.0, 0.5)], 100_000.0)
    assert sized.contracts == {"ESH25": 0}
    assert any("margin is not known" in n for n in sized.notes)


def test_gap_check_of_a_held_book() -> None:
    c = contract("ESH25")
    check = gap_check({"ESH25": -2}, {"ESH25": 5_000.0}, {"ESH25": c}, 60_000.0, 0.2)
    assert check.gross == 50_000.0
    assert check.margin == 5_000.0
    assert check.cash_after_gap == 50_000.0
    assert check.ok
