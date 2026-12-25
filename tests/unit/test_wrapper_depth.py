"""Wrappers nest at most MAX_WRAPPER_DEPTH deep, and a wrapper never runs
inside a copy of itself (REQ-STRAT-WRAP-5, P49: never stall)."""

from __future__ import annotations

from typing import Any

import pytest

from stonks.strategies._wrapping import MAX_WRAPPER_DEPTH
from stonks.strategies.last_trade_filter import LastTradeFilter
from stonks.strategies.regime import RegimeFilter
from stonks.strategies.trailing_stop import TrailingStopWrapper

MOMENTUM = "stonks.strategies.examples.momentum:Momentum"
PATHS = {
    cls: f"{cls.__module__}:{cls.__name__}"
    for cls in (TrailingStopWrapper, RegimeFilter, LastTradeFilter)
}


def _nest(*wrappers: type) -> dict[str, Any]:
    """Params for ``wrappers[0]`` holding the rest, then momentum."""
    params: dict[str, Any] = {"inner_class_path": MOMENTUM, "inner_params": {}}
    for cls in reversed(wrappers[1:]):
        params = {"inner_class_path": PATHS[cls], "inner_params": params}
    return params


def test_default_depth_is_three():
    assert MAX_WRAPPER_DEPTH == 3


def test_three_wrappers_build():
    outer = TrailingStopWrapper(_nest(TrailingStopWrapper, RegimeFilter, LastTradeFilter))
    assert outer.inner.inner.inner.id == "momentum"


def test_a_fourth_wrapper_is_refused_in_plain_words(monkeypatch):
    monkeypatch.setattr("stonks.strategies._wrapping.MAX_WRAPPER_DEPTH", 2)
    with pytest.raises(ValueError) as err:
        TrailingStopWrapper(_nest(TrailingStopWrapper, RegimeFilter, LastTradeFilter))
    text = str(err.value)
    assert "at most 2 wrappers" in text
    assert "3" in text
    assert "_" not in text  # plain names, not ids or class paths


def test_a_wrapper_inside_itself_is_refused():
    with pytest.raises(ValueError) as err:
        TrailingStopWrapper(_nest(TrailingStopWrapper, TrailingStopWrapper))
    assert "cannot wrap itself" in str(err.value)


def test_a_wrapper_further_down_the_chain_is_refused_too():
    with pytest.raises(ValueError) as err:
        TrailingStopWrapper(_nest(TrailingStopWrapper, RegimeFilter, TrailingStopWrapper))
    assert "cannot wrap itself" in str(err.value)


def test_the_check_runs_before_any_inner_strategy_is_built(monkeypatch):
    built: list[str] = []
    original = RegimeFilter.__init__

    def spy(self: Any, params: Any) -> None:
        built.append("regime")
        original(self, params)

    monkeypatch.setattr(RegimeFilter, "__init__", spy)
    with pytest.raises(ValueError):
        TrailingStopWrapper(_nest(TrailingStopWrapper, RegimeFilter, TrailingStopWrapper))
    assert built == []


def test_a_deep_nest_fails_fast_without_recursion():
    params: dict[str, Any] = {"inner_class_path": MOMENTUM, "inner_params": {}}
    for _ in range(5000):
        params = {"inner_class_path": PATHS[RegimeFilter], "inner_params": params}
    with pytest.raises(ValueError, match="cannot wrap itself"):
        TrailingStopWrapper(params)
