"""Ranking systems (REQ-LEAD-RANK-1, decision LEAD22).

A ranking system is a tree. Each leaf is one factor, a library id or a
formula, with a weight and a direction. Each group holds leaves and other
groups, with a weight of its own. On each day the system gives every name
one score from 0 to 100:

1. **Leaf rank.** Each leaf's values across the names of that day become a
   rank from 0 (worst) to 1 (best) in the leaf's direction. Ties share the
   average rank. A name with no value takes the system's ``missing`` rank:
   ``middle`` (0.5) or ``lowest`` (0).
2. **Group.** A group's rank is the weighted mean of its children's ranks.
3. **Score.** The root's rank across the names of the day becomes the
   score, 0 for the worst name and 100 for the best. A lone name scores 100.

A name with no value for any leaf gets no score that day.

A ranking system *is* a :class:`~stonks.factors.base.Factor`
(:class:`RankingFactor`), so the tools that take a factor take it too (one
engine, P44). Its values are the scores, higher is better.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Iterator, Mapping, Sequence
from datetime import datetime
from typing import Annotated, Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Discriminator, Field, Tag, model_validator

from stonks.core.interval import Interval
from stonks.factors.base import ExpressionFactor, Factor, FactorKind
from stonks.factors.engine import PanelRequest
from stonks.factors.panels import FactorEngine
from stonks.factors.registry import resolve_factor

__all__ = [
    "MAX_DEPTH",
    "MAX_LEAVES",
    "MISSING_RANK",
    "RankGroup",
    "RankLeaf",
    "RankingFactor",
    "RankingSpec",
    "leaf_rank",
    "score_frame",
    "scores_from_ranks",
]

#: The most factors or formulas one system may hold.
MAX_LEAVES = 50
#: The most levels of groups below the root.
MAX_DEPTH = 5

Direction = Literal["higher", "lower"]
Missing = Literal["middle", "lowest"]
#: The rank a missing value takes.
MISSING_RANK: Mapping[str, float] = {"middle": 0.5, "lowest": 0.0}


def _node_kind(node: Any) -> str:
    """A node's ``kind``; a node that does not say is a group when it has
    children and a factor otherwise."""
    if isinstance(node, dict):
        kind = node.get("kind")
        if kind is None:
            return "group" if "children" in node else "factor"
        return str(kind)
    return str(getattr(node, "kind", "factor"))


class RankLeaf(BaseModel):
    """One factor of a ranking system."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["factor"] = "factor"
    #: A library factor id or a formula in the expression language.
    factor: str = Field(min_length=1, max_length=2000)
    weight: float = Field(default=1.0, gt=0.0, le=1000.0)
    #: Which end ranks best. Empty: the factor's own direction.
    direction: Direction | None = None


class RankGroup(BaseModel):
    """A weighted group of factors and smaller groups."""

    model_config = ConfigDict(extra="forbid")

    kind: Literal["group"] = "group"
    name: str = Field(default="", max_length=80)
    weight: float = Field(default=1.0, gt=0.0, le=1000.0)
    children: list[
        Annotated[
            Annotated[RankLeaf, Tag("factor")] | Annotated[RankGroup, Tag("group")],
            Discriminator(_node_kind),
        ]
    ] = Field(min_length=1, max_length=MAX_LEAVES)


class RankingSpec(BaseModel):
    """What a saved ranking system holds: its tree and its missing rule."""

    model_config = ConfigDict(extra="forbid")

    root: RankGroup
    #: The rank a name takes for a factor it has no value for.
    missing: Missing = "middle"

    @model_validator(mode="after")
    def _limits(self) -> RankingSpec:
        leaves = list(self.leaves())
        if len(leaves) > MAX_LEAVES:
            raise ValueError(
                f"a ranking system holds at most {MAX_LEAVES} factors, this one has {len(leaves)}"
            )
        if _depth(self.root) > MAX_DEPTH:
            raise ValueError(f"groups may nest at most {MAX_DEPTH} levels deep")
        return self

    def leaves(self) -> Iterator[RankLeaf]:
        """Every leaf, depth first, in the tree's order."""
        yield from _leaves(self.root)

    def fingerprint(self) -> str:
        """A short hash of the tree, the same for the same system."""
        text = json.dumps(self.model_dump(mode="json"), sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:16]

    def same_test(self) -> str:
        """A hash of what the tree computes: group names are left out and
        weights count only against their siblings, so a renamed or evenly
        scaled copy has the same one (REQ-LEAD-RANK-8)."""
        payload = {"root": _shape(self.root, 1.0), "missing": self.missing}
        text = json.dumps(payload, sort_keys=True)
        return hashlib.sha256(text.encode()).hexdigest()[:32]

    def shares(self) -> list[float]:
        """Each leaf's share of the whole system, in :meth:`leaves` order:
        its weight among its siblings times its groups' shares. They sum
        to 1."""
        return list(_shares(self.root, 1.0))


def _shape(group: RankGroup, share: float) -> list[Any]:
    total = sum(c.weight for c in group.children)
    out: list[Any] = [round(share, 9)]
    for child in group.children:
        mine = child.weight / total
        if isinstance(child, RankLeaf):
            out.append([child.factor.strip(), child.direction, round(mine, 9)])
        else:
            out.append(_shape(child, mine))
    return out


def _shares(group: RankGroup, share: float) -> Iterator[float]:
    total = sum(c.weight for c in group.children)
    for child in group.children:
        mine = share * child.weight / total
        if isinstance(child, RankLeaf):
            yield mine
        else:
            yield from _shares(child, mine)


def _leaves(group: RankGroup) -> Iterator[RankLeaf]:
    for child in group.children:
        if isinstance(child, RankLeaf):
            yield child
        else:
            yield from _leaves(child)


def _depth(group: RankGroup) -> int:
    inner = [_depth(c) for c in group.children if isinstance(c, RankGroup)]
    return 1 + max(inner) if inner else 0


# ---- scoring ---------------------------------------------------------------------------


def leaf_rank(values: pd.DataFrame, sign: int) -> pd.DataFrame:
    """Dates by tickers ranks from 0 (worst) to 1 (best) across each row,
    after turning the values by ``sign``. Ties share the average rank, a
    row with one value ranks it 1, and a missing value stays missing."""
    oriented = values.astype(float) * float(sign)
    oriented = oriented.where(np.isfinite(oriented))
    ranks = oriented.rank(axis=1, method="average")
    count = oriented.notna().sum(axis=1)
    spread = (count - 1).where(count > 1)
    out = ranks.sub(1.0).div(spread, axis=0)
    lone = np.repeat((count == 1).to_numpy()[:, None], oriented.shape[1], axis=1)
    return out.mask(oriented.notna() & lone, 1.0)


def scores_from_ranks(composite: pd.DataFrame) -> pd.DataFrame:
    """The composite ranks of each row as scores from 0 to 100."""
    return leaf_rank(composite, 1) * 100.0


def score_frame(
    spec: RankingSpec,
    leaf_values: Mapping[int, pd.DataFrame],
    signs: Mapping[int, int],
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """``(scores, missing counts)``, both dates by tickers.

    ``leaf_values`` holds each leaf's values by its position in
    :meth:`RankingSpec.leaves`, ``signs`` its direction (+1 or -1). A name
    with no value for any leaf has no score."""
    frames = [leaf_values[i] for i in range(len(leaf_values))]
    index = frames[0].index
    columns = frames[0].columns
    for frame in frames[1:]:
        index = index.union(frame.index)
        columns = columns.union(frame.columns, sort=False)
    aligned = {i: f.reindex(index=index, columns=columns) for i, f in enumerate(frames)}
    fill = MISSING_RANK[spec.missing]
    ranks = {i: leaf_rank(aligned[i], signs[i]) for i in aligned}
    missing = sum((~aligned[i].notna()).astype(int) for i in aligned)
    assert isinstance(missing, pd.DataFrame)
    counter = iter(range(len(frames)))

    def combine(group: RankGroup) -> pd.DataFrame:
        total = pd.DataFrame(0.0, index=index, columns=columns)
        weight = 0.0
        for child in group.children:
            if isinstance(child, RankLeaf):
                part = ranks[next(counter)].fillna(fill)
            else:
                part = combine(child)
            total = total + part * child.weight
            weight += child.weight
        return total / weight

    composite = combine(spec.root)
    scored = missing < len(frames)
    scores = scores_from_ranks(composite.where(scored))
    return scores, missing.where(scored)


# ---- as a factor ------------------------------------------------------------------------


class RankingFactor(Factor):
    """A ranking system as a factor: its values are the scores (0 to 100)."""

    kind: FactorKind = "ranking"
    family = "ranking"
    direction = 1
    whole_window = False

    def __init__(
        self,
        spec: RankingSpec,
        *,
        id: str = "",
        name: str = "",
        resolve: Callable[[str], Factor] = resolve_factor,
    ) -> None:
        self.spec = spec
        self.id = id or f"ranking:{spec.fingerprint()}"
        self.description = name or "ranking system"
        self.hypothesis = ""
        self._leaves: list[tuple[RankLeaf, Factor]] = [
            (leaf, resolve(leaf.factor)) for leaf in spec.leaves()
        ]
        classes: set[str] | None = None
        for _, factor in self._leaves:
            mine = set(factor.asset_classes)
            classes = mine if classes is None else classes & mine
        self.asset_classes = tuple(sorted(classes or ()))
        self.tables = tuple(sorted({t for _, f in self._leaves for t in f.tables}))
        self.bar_days = max((f.bar_days for _, f in self._leaves), default=0)
        self.reference_tickers = tuple(
            sorted({t for _, f in self._leaves for t in f.reference_tickers})
        )

    @property
    def cache_token(self) -> str:
        token = f"v1:ranking:{self.spec.fingerprint()}"
        # a trained model's versions decide its values, not its id alone
        models = [f.cache_token for f in self.leaf_factors() if f.kind == "model"]
        return "|".join([token, *models])

    @property
    def lookback_bars(self) -> int:
        return max((f.lookback_bars for _, f in self._leaves), default=0)

    def signs(self) -> dict[int, int]:
        """Each leaf's direction as +1 or -1, by position."""
        out: dict[int, int] = {}
        for i, (leaf, factor) in enumerate(self._leaves):
            if leaf.direction is None:
                out[i] = 1 if factor.direction >= 0 else -1
            else:
                out[i] = 1 if leaf.direction == "higher" else -1
        return out

    def leaf_factors(self) -> list[Factor]:
        return [f for _, f in self._leaves]

    def score_panels(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """``(scores, missing counts)`` over ``request``'s window."""
        from stonks.factors.leaf_panels import node_panels

        # the formulas share one read of the bars (REQ-LEAD-RANK-11)
        formulas = [
            (i, f.node) for i, (_, f) in enumerate(self._leaves) if isinstance(f, ExpressionFactor)
        ]
        found = node_panels([node for _, node in formulas], lake, request, dates)
        values = {i: panel for (i, _), panel in zip(formulas, found, strict=True)}
        engine = FactorEngine(lake)  # leaves that read one scorecard share it
        for i, (_, factor) in enumerate(self._leaves):
            if i not in values:
                values[i] = engine.panel(factor, request, dates)
        return score_frame(self.spec, values, self.signs())

    def panel(
        self, lake: Any, request: PanelRequest, dates: pd.DatetimeIndex | None = None
    ) -> pd.DataFrame:
        scores, _ = self.score_panels(lake, request, dates)
        return scores

    def scores_at(
        self,
        lake: Any,
        tickers: Sequence[str],
        as_of: datetime,
        interval: Interval = Interval.DAY_1,
    ) -> tuple[dict[str, float], dict[str, int]]:
        """``({ticker: score}, {ticker: factors missing})`` known at a
        decision on ``as_of``. Names with no value at all are left out."""
        names = list(dict.fromkeys(tickers))
        if not names:
            return {}, {}
        stamp = pd.Timestamp(as_of)
        values = {
            i: pd.DataFrame(
                [f.values_at(lake, names, as_of, interval)], index=[stamp], columns=names
            ).astype(float)
            for i, (_, f) in enumerate(self._leaves)
        }
        scores, missing = score_frame(self.spec, values, self.signs())
        row, gaps = scores.iloc[0], missing.iloc[0]
        got = {t: float(v) for t, v in row.items() if v is not None and math.isfinite(v)}
        return got, {t: int(gaps[t]) for t in got}

    def values_at(
        self,
        lake: Any,
        tickers: Sequence[str],
        as_of: datetime,
        interval: Interval = Interval.DAY_1,
    ) -> dict[str, float]:
        scores, _ = self.scores_at(lake, tickers, as_of, interval)
        return scores

    def to_dict(self) -> dict[str, Any]:
        out = super().to_dict()
        out["ranking"] = self.spec.model_dump(mode="json")
        return out

    def __repr__(self) -> str:
        return f"RankingFactor({self.id!r}, {len(self._leaves)} factors)"
