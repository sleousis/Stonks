"""The ranker and the strategy pool at their edges: a lake that cannot read
universe membership, a strategy that fails on one ticker, and a pool asked
for more instances than were declared."""

from __future__ import annotations

from typing import Any

from stonks.production.ranker import Ranker, StrategyPool
from stonks.sandbox import SandboxTimeout
from tests.unit.test_ranker_pit import AS_OF, _Lake, _ranker, _Recorder, _Registry


class _NoMembership(_Lake):
    def __getattribute__(self, name: str) -> Any:
        if name == "members_between":
            raise AttributeError(name)
        return super().__getattribute__(name)


def test_a_lake_without_membership_scores_the_whole_universe():
    strategy = _Recorder()
    signals = _ranker(_NoMembership(), strategy, universe_id="idx").score(AS_OF)
    assert sorted(signals.scores["s"]) == ["A.US", "B.US", "C.US"]


class _FailsOnB(_Recorder):
    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        if ticker == "B.US":
            raise ValueError("no data for B")
        return 1.0 if ticker == "A.US" else None


def test_a_ticker_that_fails_is_skipped_and_the_others_scored():
    signals = _ranker(_Lake(), _FailsOnB()).score(AS_OF)
    assert signals.scores["s"] == {"A.US": 1.0}
    failure = signals.unscored["s"]
    assert failure.tickers == {"B.US"} and "no data for B" in failure.error


class _Stops(_Recorder):
    """The sandbox worker is stopped on B, after A was scored."""

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        super().estimate_return(ticker, as_of, lake)
        if ticker == "B.US":
            raise SandboxTimeout("the call passed its time limit")
        return 1.0


def test_a_strategy_whose_worker_stops_is_not_scored_at_all():
    """Never the names before the stop, and never "no opinion"."""
    strategy = _Stops()
    signals = _ranker(_Lake(), strategy).score(AS_OF)
    assert "s" not in signals.scores and signals.unscored["s"].whole
    assert signals.strategy_ids == ["s"] and signals.ranked() == []
    assert [t for t, _ in strategy.seen] == ["A.US", "B.US"]  # C would wait for it too


def test_a_strategy_that_does_not_load_is_named():
    class Registry(_Registry):
        def load(self, sid: str) -> Any:
            raise ImportError("renamed class")

    ranker = Ranker(
        registry=Registry({"s": None}),  # type: ignore[arg-type]
        lake=_Lake(),  # type: ignore[arg-type]
        universe=["A.US"],
    )
    signals = ranker.score(AS_OF)
    assert signals.scores == {} and signals.unscored["s"].whole
    assert signals.unscored["s"].error == "ImportError: renamed class"
    merged = _ranker(_Lake(), _Recorder()).score(AS_OF).merged(signals)
    assert merged.unscored["s"].whole


class _Counter:
    applicable_asset_classes = ("equity",)

    def __init__(self) -> None:
        self.state: list[str] = []


def test_an_unexpected_consumer_gets_a_fresh_copy_not_the_scoring_instance():
    loads: list[str] = []

    class Registry(_Registry):
        def load(self, sid: str) -> Any:
            loads.append(sid)
            return _Counter()

    pool = StrategyPool(Registry({"s": None}), lake=object())  # type: ignore[arg-type]
    pool.expect("s", 1)
    first = pool.checkout("s")
    first.state.append("decided")  # the scoring instance now carries a decision
    second = pool.checkout("s")
    third = pool.checkout("s")
    assert second is not first and second.state == []
    assert third is not second and third.state == []
    assert loads == ["s", "s"]  # the first load, then one pristine copy from the registry
