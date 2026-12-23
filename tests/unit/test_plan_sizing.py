"""What a plan date buys: the money split toward the mix, whole shares, the
rest carried (REQ-LEAD-MSG-1, REQ-LEAD-MSG-2)."""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stonks.plans.sizing import size_lines


def test_an_empty_book_splits_the_money_by_the_weights() -> None:
    out = size_lines(1_000.0, {"A.US": 0.6, "B.US": 0.4}, {"A.US": 100.0, "B.US": 30.0}, {})
    by = {line.ticker: line for line in out.lines}
    assert by["A.US"].shares == 6 and by["A.US"].money == pytest.approx(600.0)
    assert by["B.US"].shares == 13  # 400 / 30 = 13.3
    assert out.leftover == pytest.approx(1_000.0 - 600.0 - 390.0)


def test_holdings_already_above_target_get_nothing() -> None:
    # A is worth 900 against a target of 0.5 * 1100 = 550, so B gets it all
    out = size_lines(200.0, {"A.US": 0.5, "B.US": 0.5}, {"A.US": 100.0, "B.US": 10.0}, {"A.US": 9})
    by = {line.ticker: line for line in out.lines}
    assert by["A.US"].shares == 0 and by["A.US"].money == pytest.approx(0.0)
    assert by["B.US"].shares == 20 and out.leftover == pytest.approx(0.0)


def test_a_ticker_without_a_price_keeps_its_money_carried() -> None:
    out = size_lines(100.0, {"A.US": 0.5, "B.US": 0.5}, {"A.US": 10.0}, {})
    by = {line.ticker: line for line in out.lines}
    assert by["B.US"].shares == 0 and by["B.US"].reason == "no_price"
    assert by["A.US"].shares == 5
    assert out.leftover == pytest.approx(50.0)


def test_one_share_dearer_than_its_money_is_carried_with_a_reason() -> None:
    out = size_lines(100.0, {"A.US": 1.0}, {"A.US": 150.0}, {})
    [line] = out.lines
    assert line.shares == 0 and line.reason == "below_one_share"
    assert out.leftover == pytest.approx(100.0)


@settings(deadline=None)
@given(
    money=st.floats(min_value=1, max_value=50_000),
    prices=st.lists(st.floats(min_value=0.5, max_value=2_000), min_size=1, max_size=5),
    held=st.lists(st.integers(min_value=0, max_value=500), min_size=5, max_size=5),
)
def test_never_spends_more_than_the_money_and_every_cent_is_accounted(
    money: float, prices: list[float], held: list[int]
) -> None:
    tickers = [f"T{i}.US" for i in range(len(prices))]
    weights = {t: 1 / len(tickers) for t in tickers}
    out = size_lines(
        money,
        weights,
        dict(zip(tickers, prices, strict=True)),
        dict(zip(tickers, held, strict=False)),
    )
    spent = sum(line.shares * prices[tickers.index(line.ticker)] for line in out.lines)
    assert spent <= money + 1e-6
    assert out.leftover == pytest.approx(money - spent, abs=0.011)
    assert all(line.shares >= 0 and float(line.shares).is_integer() for line in out.lines)
    assert all(math.isfinite(line.money) for line in out.lines)
