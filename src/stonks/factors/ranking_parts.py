"""Why a name has its score in a ranking system (REQ-LEAD-RANK-5).

:func:`explain_name` opens one name of a ranked universe on a day. For each
factor of the tree it gives the value, the name's place among the names
with a value, its share of the whole system, and how many of the score's
points came from it. The parts add up to the score:

- a factor's **points** are its share times its rank from 0 to 100 (a
  missing value takes the system's missing rank), so they add up to the
  name's weighted average rank;
- the **score** is that average ranked again across all the names, from 0 to
  100. Each factor's **part** is its points scaled by the score over the
  average, so the parts add up to the score itself.

A factor on statements also carries the newest filing date behind the value
and the weakest evidence grade among the figures of that period
(:mod:`stonks.store.evidence`). A grouped formula says when the name's group
was too small and the whole universe stood in (REQ-LEAD-RANK-3).
"""

from __future__ import annotations

import math
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from typing import Any

import pandas as pd

from stonks.core.interval import Interval
from stonks.core.timeutil import day_start
from stonks.factors.base import ExpressionFactor, Factor
from stonks.factors.engine import evaluate_long, prepare_bars, read_bars, warmup_days
from stonks.factors.expression import groups_of
from stonks.factors.groups import sector_labels
from stonks.factors.ranking import (
    MISSING_RANK,
    RankGroup,
    RankingFactor,
    RankLeaf,
    leaf_rank,
    score_frame,
)
from stonks.factors.sources import statement_tables, value_sources
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.evidence import EVIDENCE_GRADES
from stonks.strategies._common import as_datetime, visible_cutoff

__all__ = ["NameParts", "RankPart", "explain_name", "used_whole_universe"]


@dataclass(frozen=True)
class RankPart:
    #: A library factor id, a formula or a trained model's id.
    factor: str
    #: The names of the groups it sits in, outermost first.
    groups: tuple[str, ...]
    #: Which end ranks best.
    direction: str
    #: Its weight among its siblings, as the person typed it.
    weight: float
    #: Its share of the whole system, 0 to 1.
    share: float
    #: ``None``: the name has no value for it that day.
    value: float | None
    #: What ``value`` is counted in, ``None`` when it is not money.
    currency: str | None
    #: 1 is the best of ``ranked`` names with a value, ties share a place.
    place: int | None
    ranked: int
    #: 0 (worst) to 100 (best), the missing rank for a missing value.
    rank: float
    #: ``share`` times ``rank``.
    points: float
    #: What it adds to the score.
    score_part: float
    #: The statement tables it reads, empty for a factor on prices.
    statements: tuple[str, ...] = ()
    #: The newest filing behind the value, ``None`` for a factor on prices.
    filing_date: date | None = None
    #: The weakest evidence grade among that period's figures.
    grade: str | None = None
    #: The name's group had too few names, so the whole universe was used.
    whole_universe: bool = False


@dataclass(frozen=True)
class NameParts:
    ticker: str
    score: float | None
    #: 1 is the best of ``ranked`` scored names.
    rank: int | None
    ranked: int
    #: The weighted average rank, 0 to 100, before the final ranking.
    average: float | None
    missing_factors: int
    parts: list[RankPart] = field(default_factory=list)


def explain_name(
    factor: RankingFactor, lake: Any, tickers: Sequence[str], ticker: str, as_of: date
) -> NameParts:
    """The parts of ``ticker``'s score among ``tickers`` at the close of
    ``as_of`` (module doc). A name with no value for any factor has no
    score, and its parts say what was missing."""
    names = list(dict.fromkeys(tickers))
    if ticker not in names:
        raise ValueError(f"{ticker} is not in this universe on {as_of}")
    at = datetime.combine(as_of, time())
    stamp = pd.Timestamp(at)
    signs = factor.signs()
    leaves = factor.leaf_factors()
    values = {
        i: pd.DataFrame([f.values_at(lake, names, at)], index=[stamp], columns=names).astype(float)
        for i, f in enumerate(leaves)
    }
    scores, missing = score_frame(factor.spec, values, signs)
    row = scores.iloc[0].dropna()
    score = float(row[ticker]) if ticker in row.index else None
    ordered = sorted(row.index, key=lambda t: (-float(row[t]), str(t)))
    fill = MISSING_RANK[factor.spec.missing]
    drafts: list[dict[str, Any]] = []
    for i, ((leaf, groups), share) in enumerate(
        zip(_paths(factor.spec.root), factor.spec.shares(), strict=True)
    ):
        own = values[i].iloc[0]
        value = float(own[ticker]) if math.isfinite(own[ticker]) else None
        ranked = leaf_rank(values[i], signs[i]).iloc[0]
        rank = 100.0 * (float(ranked[ticker]) if value is not None else fill)
        filing, grade = (
            _filing(lake, leaves[i], ticker, as_of) if value is not None else (None,) * 2
        )
        drafts.append(
            {
                "factor": leaf.factor,
                "groups": groups,
                "direction": "higher" if signs[i] > 0 else "lower",
                "weight": leaf.weight,
                "share": share,
                "value": value,
                "currency": leaves[i].currency,
                "place": None
                if value is None
                else 1 + int(((own * signs[i]) > value * signs[i]).sum()),
                "ranked": int(own.notna().sum()),
                "rank": rank,
                "points": share * rank,
                "statements": tuple(statement_tables(leaves[i])),
                "filing_date": filing,
                "grade": grade,
                "whole_universe": value is not None
                and used_whole_universe(leaves[i], lake, names, ticker, at),
            }
        )
    average = sum(d["points"] for d in drafts)
    scale = 0.0 if score is None or average <= 0 else score / average
    return NameParts(
        ticker=ticker,
        score=score,
        rank=None if score is None else ordered.index(ticker) + 1,
        ranked=len(ordered),
        average=None if score is None else average,
        missing_factors=(int(missing.iloc[0][ticker]) if score is not None else len(leaves)),
        parts=[RankPart(**d, score_part=d["points"] * scale) for d in drafts],
    )


def _paths(
    group: RankGroup, above: tuple[str, ...] = ()
) -> Iterator[tuple[RankLeaf, tuple[str, ...]]]:
    """Each leaf with the names of its groups, in the tree's order."""
    for child in group.children:
        if isinstance(child, RankLeaf):
            yield child, above
        else:
            yield from _paths(child, (*above, child.name) if child.name else above)


def _filing(lake: Any, factor: Factor, ticker: str, as_of: date) -> tuple[date | None, str | None]:
    """The newest filing date and the weakest grade behind the value."""
    found = value_sources(lake, factor, ticker, as_of, periods=1)
    if found.empty:
        return None, None
    filed = [d for d in found["filing_date"] if isinstance(d, date)]
    grades = {str(g) for g in found["grade"] if isinstance(g, str)}
    weakest = [g for g in EVIDENCE_GRADES if g in grades]
    return (max(filed) if filed else None), (weakest[-1] if weakest else None)


def used_whole_universe(
    factor: Factor, lake: Any, tickers: Sequence[str], ticker: str, as_of: Any
) -> bool:
    """Whether a grouped formula ranked ``ticker`` against the whole universe
    because its group was missing or too small on the day."""
    if not isinstance(factor, ExpressionFactor) or not groups_of(factor.node):
        return False
    interval = Interval.DAY_1
    at = as_datetime(as_of)
    lo = day_start(at.date() - timedelta(days=warmup_days(factor.lookback_bars, interval) + 10))
    raw = read_bars(lake, tickers, interval, lo, visible_cutoff(at, interval))
    if raw.empty:
        return False
    stamps = pd.DatetimeIndex(sorted(pd.to_datetime(raw["timestamp"]).unique()))
    sectors = (
        sector_labels(lake, tickers, stamps, decision_interval=interval)
        if "sector" in groups_of(factor.node)
        else None
    )
    actions = LakeCorporateActions(lake).load(list(tickers))
    long = evaluate_long(factor.node, prepare_bars(raw, actions, sectors=sectors))
    mine = pd.DataFrame(long[long["ticker"] == ticker]).sort_values("timestamp")
    return bool(len(mine)) and bool(mine["group_fallback"].fillna(False).iloc[-1])
