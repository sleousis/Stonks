"""Ranking systems (REQ-LEAD-RANK-1): a tree of up to 50 factors or
formulas with weights, groups and a direction each, scored 0 to 100 per name
and day, and usable wherever a factor is (LEAD22)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd
import pytest
from pydantic import ValidationError

from stonks.factors.base import Factor
from stonks.factors.engine import PanelRequest
from stonks.factors.ranking import (
    MAX_LEAVES,
    RankGroup,
    RankingFactor,
    RankingSpec,
    RankLeaf,
    leaf_rank,
    score_frame,
)

DAYS = pd.DatetimeIndex(["2026-01-05", "2026-01-06"])
NAMES = ["A.US", "B.US", "C.US", "D.US"]


class _Fixed(Factor):
    """A factor whose values are given."""

    kind = "expression"
    family = "test"
    description = "fixed"

    def __init__(self, id: str, frame: pd.DataFrame, direction: int = 1) -> None:
        self.id = id
        self.frame = frame
        self.direction = direction

    def panel(self, lake: Any, request: PanelRequest, dates=None) -> pd.DataFrame:
        out = self.frame.reindex(columns=list(request.universe))
        return out if dates is None else out.reindex(dates)

    def values_at(self, lake, tickers, as_of, interval=None) -> dict[str, float]:
        row = self.frame.loc[pd.Timestamp(as_of)]
        return {t: float(row[t]) for t in tickers if t in row and pd.notna(row[t])}


def _frame(*rows: list[float | None]) -> pd.DataFrame:
    return pd.DataFrame(list(rows), index=DAYS[: len(rows)], columns=NAMES, dtype=float)


def _spec(*children: RankLeaf | RankGroup, missing: str = "middle") -> RankingSpec:
    return RankingSpec(root=RankGroup(children=list(children)), missing=missing)  # type: ignore[arg-type]


def test_a_tree_holds_at_most_50_factors_and_nests_groups():
    leaves = [RankLeaf(factor=f"f{i}") for i in range(MAX_LEAVES)]
    half = RankGroup(name="value", children=leaves[:25])
    spec = _spec(half, *leaves[25:])
    assert len(list(spec.leaves())) == 50
    with pytest.raises(ValidationError, match="at most 50 factors"):
        _spec(half, *leaves[25:], RankLeaf(factor="extra"))
    with pytest.raises(ValidationError):
        RankLeaf(factor="x", weight=0)
    with pytest.raises(ValidationError):
        RankLeaf(factor="x", direction="up")  # type: ignore[arg-type]
    deep: RankGroup = RankGroup(children=[RankLeaf(factor="x")])
    for _ in range(6):
        deep = RankGroup(children=[deep])
    with pytest.raises(ValidationError, match="nest"):
        RankingSpec(root=deep)
    # the same tree, the same fingerprint
    assert spec.fingerprint() == RankingSpec.model_validate(spec.model_dump()).fingerprint()


def test_leaf_rank_runs_from_worst_to_best_and_shares_ties():
    ranks = leaf_rank(_frame([1, 2, 2, 4], [5, None, None, None]), 1)
    assert ranks.iloc[0].tolist() == [0.0, 0.5, 0.5, 1.0]
    assert ranks.iloc[1, 0] == 1.0  # a lone value is the best
    assert ranks.iloc[1, 1:].isna().all()
    lower = leaf_rank(_frame([1, 2, 3, 4]), -1)
    assert lower.iloc[0].tolist() == [1.0, 2 / 3, 1 / 3, 0.0]


def test_scores_weigh_groups_and_directions_into_0_to_100():
    cheap = _frame([1, 2, 3, 4])  # lower is better
    growth = _frame([4, 3, 2, 1])  # higher is better
    spec = _spec(
        RankLeaf(factor="cheap", direction="lower", weight=1),
        RankGroup(name="growth", weight=3, children=[RankLeaf(factor="growth")]),
    )
    scores, missing = score_frame(spec, {0: cheap, 1: growth}, {0: -1, 1: 1})
    row = scores.iloc[0]
    assert row["A.US"] == 100.0 and row["D.US"] == 0.0
    assert row.between(0, 100).all()
    assert missing.iloc[0].tolist() == [0, 0, 0, 0]
    # with the weight on cheapness the order holds (both agree)
    tilted = _spec(RankLeaf(factor="cheap", direction="lower", weight=5), RankLeaf(factor="g"))
    again, _ = score_frame(tilted, {0: cheap, 1: growth}, {0: -1, 1: 1})
    assert again.iloc[0].idxmax() == "A.US"


def test_the_missing_rule_and_names_without_any_value():
    a = _frame([1, 2, None, None])
    b = _frame([1, 2, 3, None])
    middle, missing = score_frame(
        _spec(RankLeaf(factor="a"), RankLeaf(factor="b")), {0: a, 1: b}, {0: 1, 1: 1}
    )
    assert np.isnan(middle.iloc[0]["D.US"])  # no value at all: no score
    assert missing.iloc[0][["A.US", "B.US", "C.US"]].tolist() == [0, 0, 1]
    # middle: C takes 0.5 on a, so it ties with B
    assert middle.iloc[0][["A.US", "B.US", "C.US"]].tolist() == [0.0, 75.0, 75.0]
    lowest, _ = score_frame(
        _spec(RankLeaf(factor="a"), RankLeaf(factor="b"), missing="lowest"),
        {0: a, 1: b},
        {0: 1, 1: 1},
    )
    # lowest: C takes 0 on a, so it falls behind B
    assert lowest.iloc[0][["A.US", "B.US", "C.US"]].tolist() == [0.0, 100.0, 50.0]


def test_a_ranking_system_is_a_factor_with_panels_and_values():
    cheap = _Fixed("cheap", _frame([1, 2, 3, 4], [4, 3, 2, 1]), direction=-1)
    mom = _Fixed("mom", _frame([1, 2, 3, 4], [1, 2, 3, 4]))
    factors = {"cheap": cheap, "mom": mom}
    spec = _spec(RankLeaf(factor="cheap"), RankLeaf(factor="mom", weight=3))
    system = RankingFactor(spec, id="rs_1", name="Value and momentum", resolve=factors.__getitem__)
    assert isinstance(system, Factor)
    assert system.kind == "ranking" and system.direction == 1
    assert system.signs() == {0: -1, 1: 1}  # the factor's own direction when not set
    request = PanelRequest(tuple(NAMES), date(2026, 1, 5), date(2026, 1, 6))
    panel = system.panel(None, request)
    assert panel.shape == (2, 4)
    assert panel.iloc[0]["D.US"] == 100.0  # momentum weighs 3 to 1
    assert panel.iloc[1]["D.US"] == 100.0 and panel.iloc[1]["A.US"] == 0.0
    scores, missing = system.scores_at(None, NAMES, datetime(2026, 1, 6))
    assert scores == panel.iloc[1].to_dict()
    assert set(missing.values()) == {0}
    assert system.values_at(None, NAMES, datetime(2026, 1, 6)) == scores
    assert system.to_dict()["ranking"]["root"]["children"][1]["weight"] == 3


def test_leaves_resolve_library_ids_and_formulas():
    spec = _spec(RankLeaf(factor="mom_12_1"), RankLeaf(factor="$close / Ref($close, 20) - 1"))
    system = RankingFactor(spec)
    assert next(f.id for f in system.leaf_factors()) == "mom_12_1"
    assert system.lookback_bars >= 252
    assert system.id.startswith("ranking:")
