"""REQ-STRAT-WRAP-6: the wrapper chain in words."""

from __future__ import annotations

import pytest

from stonks.features.regime_conditions import build_condition, condition_kinds
from stonks.lab.catalog import wrapper_classes
from stonks.strategies._wrapping import InnerStrategyWrapper
from stonks.strategies.examples.momentum import Momentum
from stonks.strategies.feature_regime import FeatureRegimeFilter
from stonks.strategies.last_trade_filter import LastTradeFilter
from stonks.strategies.latent_regime import LatentRegimeFilter
from stonks.strategies.macro_regime import MacroRegimeFilter
from stonks.strategies.regime import RegimeFilter
from stonks.strategies.trailing_stop import TrailingStopWrapper
from stonks.strategies.words import strategy_words

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"


def _words(cls, **params) -> str:
    return strategy_words(cls({"inner_class_path": MOMENTUM, **params}))


def test_a_plain_strategy_has_no_chain():
    assert strategy_words(Momentum({})) == ""


def test_the_example_of_the_requirement():
    assert _words(RegimeFilter, mode="exit_all") == (
        "Momentum, only when the market is above its 200-day average"
    )


@pytest.mark.parametrize(
    ("params", "clause"),
    [
        ({}, "buying only when the market is above its 200-day average"),
        ({"mode": "scale"}, "buying less unless the market is above its 200-day average"),
        (
            {"conditions": [{"kind": "price_trend", "ticker": "QQQ.US", "sma": 50}]},
            "buying only when QQQ.US is above its 50-day average",
        ),
        (
            {"conditions": [{"kind": "price_trend"}, {"kind": "yield_curve"}]},
            "buying only when the market is above its 200-day average"
            " and long bonds yield at least as much as short ones",
        ),
        (
            {"conditions": [{"kind": "price_trend"}, {"kind": "yield_curve"}], "k": 2},
            "buying only when at least 1 of these 2 holds: the market is above its"
            " 200-day average, long bonds yield at least as much as short ones",
        ),
    ],
)
def test_the_bear_market_filter(params, clause):
    assert _words(RegimeFilter, **params) == f"Momentum, {clause}"


def test_the_other_wrappers():
    assert _words(MacroRegimeFilter) == (
        "Momentum, only when the latest change in unemployment total percent (USA) is 0.5 or less"
    )
    assert _words(MacroRegimeFilter, transform="level", risk_off_when="below", threshold=2.0) == (
        "Momentum, only when unemployment total percent (USA) is 2 or more"
    )
    assert _words(LastTradeFilter) == "Momentum, buying only after a losing trade"
    assert _words(LastTradeFilter, require_last="winner").endswith("after a winning trade")
    assert _words(TrailingStopWrapper) == (
        "Momentum, with a trailing stop 3 average bar ranges below the highest price"
    )
    assert _words(LatentRegimeFilter) == "Momentum, buying only while the market is calm"
    assert _words(FeatureRegimeFilter) == (
        "Momentum, only in names whose price disorder score is 0.9 or more"
    )


def test_a_chain_reads_from_the_inside_out():
    inner = {"inner_class_path": MOMENTUM, "mode": "exit_all"}
    path = "stonks.strategies.regime:RegimeFilter"
    nested = LastTradeFilter({"inner_class_path": path, "inner_params": inner})
    assert strategy_words(nested) == (
        "Momentum, only when the market is above its 200-day average,"
        " buying only after a losing trade"
    )


def test_every_wrapper_and_condition_says_what_it_does():
    """A new one that forgets its words still reads as its title."""
    for cls in wrapper_classes().values():
        assert cls.clause_words is not InnerStrategyWrapper.clause_words, cls.__name__
    for kind in condition_kinds():
        words = build_condition({"kind": kind}).calm_words()
        assert words
        assert "_" not in words
    assert InnerStrategyWrapper.clause_words(RegimeFilter({})) == 'with "Bear market filter"'
