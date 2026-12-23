"""P32 and REQ-FLOW-BLOCK-7: a rule strategy's score is a bounded preference,
not the raw indicator, so its size alone never takes a shared book."""

from __future__ import annotations

import math
from datetime import date

import pytest

from stonks.core.types import Portfolio
from stonks.portfolio.base import ConstructionInput, get_constructor
from stonks.strategies.rule_based import RULE_SCORE_CAP, _rank_score

RAW = [-1e12, -1e6, -150.0, -1.0, -0.05, 0.0, 0.05, 1.0, 70.0, 150.0, 1e6, 1e8, 1e8 + 1, 1e12]


def test_scores_stay_inside_the_cap():
    for value in RAW:
        for order in ("desc", "asc"):
            score = _rank_score(value, order)
            assert 0.0 < score < RULE_SCORE_CAP, (value, order, score)
    assert pytest.approx(0.01) == RULE_SCORE_CAP


@pytest.mark.parametrize("order", ["desc", "asc"])
def test_scores_keep_the_rule_order_without_ties(order):
    scores = [_rank_score(v, order) for v in RAW]
    pairs = list(zip(scores, scores[1:], strict=False))
    if order == "desc":
        assert all(a < b for a, b in pairs), scores
    else:
        assert all(a > b for a, b in pairs), scores
    assert all(math.isfinite(s) for s in scores)


def test_a_price_ranked_rule_does_not_take_the_book_by_size():
    """A rule ranked by price (150) against a forecast of 3%."""
    rule = _rank_score(150.0, "desc")
    signals = {"rule": {"AAA.US": rule}, "model": {"BBB.US": 0.03}}
    book = get_constructor("single_winner").target_weights(
        ConstructionInput(
            signals=signals,
            portfolio=Portfolio(cash=1000.0),
            prices={"AAA.US": 150.0, "BBB.US": 10.0},
            vols_annual={},
            as_of=date(2026, 1, 2),
        )
    )
    assert book.meta["winner_strategy_id"] == "model"
