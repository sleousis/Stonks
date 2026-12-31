"""A copy of a code strategy holds what the strategy learned: the tick hands
one copy to each book that decides with it."""

from __future__ import annotations

import copy
from collections.abc import Iterator
from datetime import date
from typing import Any

import pytest

from stonks.core.types import Portfolio
from stonks.production.ranker import SignalSet, StrategyPool
from stonks.sandbox import SandboxCallError, SandboxError
from stonks.sandbox.process import SubprocessSandbox
from stonks.sandbox.settings import SandboxSettings
from stonks.sandbox.strategy import SandboxedStrategy, sandboxed_strategy_class

DAY = date(2026, 3, 20)

CODE = '''
from stonks.core.types import Order
from stonks.strategies.base import BaseStrategy


class Mine(BaseStrategy):
    """Sells what it scored below its fitted bar earlier on the day."""

    id = "mine"

    def __init__(self, params):
        super().__init__(params)
        self.bar = None
        self.weak = set()

    def fit(self, dataset):
        self.bar = dataset["bar"]

    def estimate_return(self, ticker, as_of, lake):
        self.lake = lake
        if self.bar is None:
            return None
        self.weak.add(ticker)
        return self.bar

    def decide(self, my_picks, portfolio, prices, as_of):
        held = sorted(t for t in portfolio.positions if t in self.weak)
        self.weak.clear()
        return [
            Order(client_id=f"x:{t}", ticker=t, side="sell", quantity=portfolio.positions[t])
            for t in held
        ]
'''


@pytest.fixture
def code(tmp_path) -> Iterator[Any]:
    opened: list[type[SandboxedStrategy]] = []

    def load(source: str) -> type[SandboxedStrategy]:
        file = tmp_path / f"mine_{len(opened)}.py"
        file.write_text(source, encoding="utf-8")
        cls = sandboxed_strategy_class(
            SubprocessSandbox(SandboxSettings()), file, f"stonks_user_strategies.{file.stem}"
        )
        opened.append(cls)
        return cls

    yield load
    for cls in opened:
        cls._host.session.close()


def _fitted(cls: type[SandboxedStrategy]) -> SandboxedStrategy:
    strategy = cls({})
    strategy.fit({"bar": 1.0})
    return strategy


def _sells(strategy: Any) -> list[str]:
    book = Portfolio(0.0, {"A.US": 3.0})
    return [o.ticker for o in strategy.decide([], book, {"A.US": 10.0}, DAY)]


def test_every_book_of_a_day_decides_with_what_the_scoring_left(code):
    strategy = _fitted(code(CODE))
    assert strategy.estimate_return("A.US", DAY, object()) == 1.0
    pool = StrategyPool(registry=None, lake=None)  # type: ignore[arg-type]
    pool.add(SignalSet(as_of=DAY, scores={"s": {}}, instances={"s": strategy}))
    pool.expect("s", 3)
    assert [_sells(pool.checkout("s")) for _ in range(3)] == [["A.US"]] * 3


def test_a_copy_goes_its_own_way(code):
    strategy = _fitted(code(CODE))
    twin = copy.deepcopy(strategy)
    twin.fit({"bar": 2.0})
    scores = [s.estimate_return("A.US", DAY, object()) for s in (strategy, twin)]
    assert scores == [1.0, 2.0]
    assert _sells(twin) == ["A.US"] and _sells(twin) == []
    assert _sells(strategy) == ["A.US"]


def test_a_strategy_that_cannot_be_copied_says_so(code):
    source = CODE.replace("self.weak = set()", "self.weak = set()\n        self.gen = iter_()")
    strategy = _fitted(code(source + "\n\ndef iter_():\n    yield 1\n"))
    with pytest.raises(SandboxCallError):
        copy.deepcopy(strategy)


def test_no_copy_of_a_fitted_strategy_whose_worker_is_gone(code):
    strategy = _fitted(code(CODE))
    type(strategy)._host.session.close()
    with pytest.raises(SandboxError):
        copy.deepcopy(strategy)


def test_a_failed_copy_never_hands_a_later_book_a_forgetful_one(code, monkeypatch):
    strategy = _fitted(code(CODE))
    pool = StrategyPool(registry=None, lake=None)  # type: ignore[arg-type]
    pool.add(SignalSet(as_of=DAY, scores={"s": {}}, instances={"s": strategy}))
    pool.expect("s", 3)

    def lost(self: Any, strategy_id: str, instance: Any) -> Any:
        raise SandboxError("the fitted state is gone")

    monkeypatch.setattr(StrategyPool, "_fork", lost)
    for _ in range(3):  # the registry is not asked for a fresh instance
        with pytest.raises(SandboxError):
            pool.checkout("s")
