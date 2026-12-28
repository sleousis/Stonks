"""What a test of a rule strategy costs before it starts (REQ-FLOW-LIMIT-2)."""

from __future__ import annotations

from datetime import date

from stonks.core.interval import Interval
from stonks.strategies.rules import TEMPLATES, validate_spec
from stonks.strategies.rules.cost import Rates, bars_between, blocks_of, estimate

RATES = Rates(per_name_bar=0.001, per_block=0.0001, per_window_bar=0.00001)


def test_bars_follow_the_window_and_the_interval() -> None:
    daily = bars_between(date(2021, 1, 1), date(2025, 12, 31), Interval.parse("1d"))
    assert 1240 <= daily <= 1280
    hourly = bars_between(date(2025, 1, 1), date(2025, 1, 31), Interval.parse("1h"))
    assert 130 <= hourly <= 150


def test_more_names_cost_more_and_the_names_that_fit_keep_the_window() -> None:
    spec = validate_spec(TEMPLATES["rsi_mean_reversion"].spec)
    small = estimate(spec, names=10, bars=1260, rates=RATES, limit=1e9)
    big = estimate(spec, names=100, bars=1260, rates=RATES, limit=60)
    assert big.seconds > small.seconds * 9
    assert big.blocks == blocks_of(spec) and big.window > 1
    assert 1 <= big.names_that_fit < 100
    fits = estimate(spec, names=big.names_that_fit, bars=1260, rates=RATES, limit=60)
    assert fits.seconds <= 60
    assert fits.bars == 1260


def test_at_least_one_name_always_fits() -> None:
    spec = validate_spec(TEMPLATES["sma_trend_following"].spec)
    tiny = estimate(spec, names=5, bars=1260, rates=RATES, limit=0.001)
    assert tiny.names_that_fit == 1
