"""A ranking system frozen as text (REQ-LEAD-RANK-2, -6): the same scores
anywhere a factor is named, with no database behind it."""

from __future__ import annotations

import pytest

from stonks.factors.ranking import RankGroup, RankingSpec, RankLeaf
from stonks.factors.ranking_ref import FrozenRanking, ranking_ref
from stonks.factors.registry import resolve_factor, resolve_factors
from stonks.strategies.examples.factor_strategy import FactorStrategy


def _spec(weight: float = 2.0) -> RankingSpec:
    return RankingSpec(
        root=RankGroup(
            children=[
                RankLeaf(factor="mom_12_1", weight=weight),
                RankLeaf(factor="low_vol_60"),
                RankLeaf(factor="$close / Ref($close, 5) - 1", direction="lower"),
            ]
        )
    )


def _frozen(**kw) -> FrozenRanking:
    given = {"id": "rks_0a1b2c3d4e5f", "version": 3, "name": 'My "best", (1)', "spec": _spec()}
    return FrozenRanking(**(given | kw))


def test_frozen_text_is_a_factor_that_keeps_its_version():
    text = _frozen().text()
    factor = resolve_factor(text)
    assert factor.id == "rks_0a1b2c3d4e5f@3" and factor.kind == "ranking"
    assert factor.description == 'My "best", (1)'
    assert [f.id for f in factor.leaf_factors()][:2] == ["mom_12_1", "low_vol_60"]
    assert FrozenRanking.read(text) == FrozenRanking.read(FrozenRanking.read(text).text())
    assert FrozenRanking.read("mom_12_1") is None


def test_freezing_writes_down_each_direction():
    """A library that later turns a factor round never turns a tested one."""
    leaves = list(FrozenRanking.read(_frozen().text()).spec.leaves())
    assert [leaf.direction for leaf in leaves] == ["higher", "lower", "lower"]


def test_frozen_text_sits_in_a_list_beside_other_factors():
    text = _frozen().text()
    got = resolve_factors(f"mom_12_1, {text}, Ref($close, 5)/$close")
    assert [f.id for f in got][:2] == ["mom_12_1", "rks_0a1b2c3d4e5f@3"]
    assert len(got) == 3


def test_a_strategy_holds_the_frozen_ranking():
    strategy = FactorStrategy({"factor": _frozen().text(), "top_pct": 0.2})
    assert strategy.factor.id == "rks_0a1b2c3d4e5f@3"
    assert strategy.required_history_bars == strategy.factor.lookback_bars + 1 + 23


@pytest.mark.parametrize(
    "text",
    [
        "ranking:{",
        "ranking:{}",
        'ranking:{"id":"x"}',
        "ranking:" + '{"a":' * 5000,
    ],
)
def test_broken_text_is_refused_in_words(text):
    with pytest.raises(ValueError, match="ranking system"):
        resolve_factor(text)


def test_a_bare_id_says_why_it_is_not_enough():
    with pytest.raises(ValueError, match="saved ranking system"):
        resolve_factor("rks_0a1b2c3d4e5f")


def test_ranking_refs_are_read_from_text():
    assert ranking_ref(" rks_0a1b2c3d4e5f ") == ("rks_0a1b2c3d4e5f", None)
    assert ranking_ref("rks_0a1b2c3d4e5f@12") == ("rks_0a1b2c3d4e5f", 12)
    assert ranking_ref("rks_0a1b2c3d4e5f@0") is None
    assert ranking_ref("mom_12_1") is None
