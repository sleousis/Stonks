"""Separate buy and sell ranks, and what the gap between them does
(REQ-LEAD-RANK-12).

A ranking strategy without a gap sells a name as soon as it leaves the top
slice, so names near the edge are bought and sold again and again. With a
gap it buys names in the top ``buy_pct`` of the ranked universe and sells a
held name only once it falls out of the wider top ``sell_pct``.

:func:`compare_rank_gap` runs the same scores both ways on the vectorised
book (:func:`~stonks.lab.vectorized.vectorized_backtest`) and reports
turnover, cost and return for each. :func:`record_rank_gap` writes both
runs as trials of one lab run, so the look at the gap is counted (P2).
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
import pandas as pd

from stonks.lab.trials import LabRunSpec, TrialLedger, TrialRecord
from stonks.lab.vectorized import vectorized_backtest

__all__ = [
    "RANK_GAP_TUNER",
    "GapResult",
    "RankGapComparison",
    "compare_rank_gap",
    "gap_holdings",
    "month_ends",
    "rank_gap_weights",
    "record_rank_gap",
]

#: The ledger's ``tuner`` of a rank gap comparison.
RANK_GAP_TUNER = "rank_gap"
_EPS = 1e-9


def month_ends(index: pd.DatetimeIndex) -> pd.DatetimeIndex:
    """The last stamp of each calendar month in ``index``."""
    if len(index) == 0:
        return index
    months = index.to_period("M")
    is_last = np.append(months[1:] != months[:-1], True)
    return index[is_last]


def gap_holdings(
    scores: Mapping[str, float],
    held: Iterable[str],
    buy_pct: float,
    sell_pct: float,
) -> set[str]:
    """The names held after one rebalance: every name in the top ``buy_pct``
    of ``scores`` (higher is better) plus each name already ``held`` that is
    still in the top ``sell_pct``. A ``sell_pct`` under ``buy_pct`` counts as
    ``buy_pct`` (no gap). Ties break by ticker."""
    valid = {t: v for t, v in scores.items() if v is not None and math.isfinite(v)}
    if not valid:
        return set()
    ordered = sorted(valid, key=lambda t: (-valid[t], t))
    n = len(ordered)
    buy = set(ordered[: max(1, math.ceil(buy_pct * n - _EPS))])
    band = set(ordered[: max(1, math.ceil(max(sell_pct, buy_pct) * n - _EPS))])
    return buy | (set(held) & band)


def rank_gap_weights(
    scores: pd.DataFrame,
    buy_pct: float,
    sell_pct: float,
    rebalance: pd.DatetimeIndex | None = None,
) -> pd.DataFrame:
    """Equal weights of the names held, decided on each ``rebalance`` stamp
    (each month's last by default) and kept until the next."""
    if not 0.0 < buy_pct <= 1.0:
        raise ValueError("buy_pct must be in (0, 1]")
    if not 0.0 <= sell_pct <= 1.0:
        raise ValueError("sell_pct must be in [0, 1]")
    days = month_ends(pd.DatetimeIndex(scores.index)) if rebalance is None else rebalance
    weights = pd.DataFrame(np.nan, index=scores.index, columns=scores.columns)
    held: set[str] = set()
    for day in days:
        if day not in scores.index:
            continue
        row = scores.loc[day]
        held = gap_holdings(row.to_dict(), held, buy_pct, sell_pct)
        target = pd.Series(0.0, index=scores.columns)
        if held:
            target[list(held)] = 1.0 / len(held)
        weights.loc[day] = target
    return weights.ffill().fillna(0.0)


@dataclass(frozen=True)
class GapResult:
    """One way of trading the scores."""

    buy_pct: float
    sell_pct: float
    #: Compounded return after costs over the window.
    total_return: float
    #: Return before costs.
    gross_return: float
    #: Sum of absolute weight changes (2.0 is selling and rebuying the book).
    turnover: float
    #: Costs as a share of equity, summed over the window.
    cost: float
    #: Mean number of names held on rebalance days.
    mean_names: float
    sharpe: float


@dataclass(frozen=True)
class RankGapComparison:
    with_gap: GapResult
    without_gap: GapResult
    cost_bps: float
    window: tuple[str, str]
    n_tickers: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "with_gap": asdict(self.with_gap),
            "without_gap": asdict(self.without_gap),
            "cost_bps": self.cost_bps,
            "window": list(self.window),
            "n_tickers": self.n_tickers,
        }


def _one(
    closes: pd.DataFrame,
    scores: pd.DataFrame,
    buy_pct: float,
    sell_pct: float,
    cost_bps: float,
    rebalance: pd.DatetimeIndex | None,
) -> GapResult:
    weights = rank_gap_weights(scores, buy_pct, sell_pct, rebalance)
    net = vectorized_backtest(closes, weights, cost_bps=cost_bps)
    gross = vectorized_backtest(closes, weights, cost_bps=0.0)
    days = month_ends(pd.DatetimeIndex(scores.index)) if rebalance is None else rebalance
    counts = (weights.reindex(days).dropna(how="all") > 0).sum(axis=1)
    return GapResult(
        buy_pct=buy_pct,
        sell_pct=max(sell_pct, buy_pct),
        total_return=net.total_return,
        gross_return=gross.total_return,
        turnover=net.turnover,
        cost=net.turnover * cost_bps / 10_000.0,
        mean_names=float(counts.mean()) if len(counts) else 0.0,
        sharpe=net.sharpe(),
    )


def compare_rank_gap(
    closes: pd.DataFrame,
    scores: pd.DataFrame,
    *,
    buy_pct: float,
    sell_pct: float,
    cost_bps: float = 10.0,
    rebalance: pd.DatetimeIndex | None = None,
) -> RankGapComparison:
    """The scores (dates by tickers, higher is better) traded with the gap
    (buy in the top ``buy_pct``, sell below the top ``sell_pct``) and
    without it (sell below the top ``buy_pct``), at ``cost_bps`` a unit of
    turnover. ``closes`` are the daily closes of the same tickers."""
    if sell_pct <= buy_pct:
        raise ValueError("the sell rank must be lower than the buy rank: sell_pct > buy_pct")
    aligned = scores.reindex(index=closes.index, columns=closes.columns)
    stamps = [pd.Timestamp(x).date().isoformat() for x in closes.index]
    window = (stamps[0], stamps[-1]) if stamps else ("", "")
    return RankGapComparison(
        with_gap=_one(closes, aligned, buy_pct, sell_pct, cost_bps, rebalance),
        without_gap=_one(closes, aligned, buy_pct, buy_pct, cost_bps, rebalance),
        cost_bps=cost_bps,
        window=window,
        n_tickers=int(closes.shape[1]),
    )


def record_rank_gap(
    ledger: TrialLedger,
    comparison: RankGapComparison,
    *,
    strategy_class: str,
    params: Mapping[str, Any] | None = None,
    universe_id: str | None = None,
    job_id: str | None = None,
) -> str:
    """Both ways as two trials of one run in ``strategy_class``'s ledger,
    scored by return after costs. Returns the run id."""
    spec = LabRunSpec(
        strategy_class=strategy_class,
        tuner=RANK_GAP_TUNER,
        objective="total_return",
        budget=2,
        dataset={
            "window": list(comparison.window),
            "interval": "1d",
            "universe_id": universe_id,
            "n_tickers": comparison.n_tickers,
            "cost_bps": comparison.cost_bps,
        },
        job_id=job_id,
    )
    base = dict(params or {})
    trials = [
        TrialRecord(
            trial_index=i,
            params=base | {"top_pct": r.buy_pct, "sell_pct": r.sell_pct},
            score=r.total_return,
        )
        for i, r in enumerate((comparison.without_gap, comparison.with_gap))
    ]
    ok = all(t.status == "ok" for t in trials)
    return ledger.record_run(spec, trials, verdict="pass" if ok else "error")
