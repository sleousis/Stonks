"""How well a cross-section of scores ranks forward returns.

Dates by names arrays in, plain numbers out. The tear sheet, the factor
bench, the signal check and the event study share these, so one signal has
one rank correlation wherever it is asked for. Buckets are those of
:mod:`stonks.stats.buckets`.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy.stats import rankdata

from stonks.stats.buckets import bucket_shares
from stonks.stats.hac import newey_west_se

__all__ = [
    "MIN_UNIVERSE",
    "HorizonIC",
    "bucket_returns",
    "horizon_ic",
    "mean_se",
    "overlap_lags",
    "rank_ic",
    "ratio",
    "turnover",
]

#: Fewer names than this and a rank correlation is noise: the analysis is ``n/a``.
MIN_UNIVERSE = 10


@dataclass(frozen=True)
class HorizonIC:
    """One horizon's rank correlations and bucket returns."""

    horizon: int
    #: Sampled dates with an IC (enough names with a score and a return).
    n_dates: int
    mean_ic: float
    ic_std: float
    icir: float
    #: Share of dates with a positive IC.
    hit_rate: float
    se_iid: float
    se_hac: float
    hac_lags: int
    t_stat_hac: float
    #: Mean forward return per score bucket, lowest scores first.
    quantile_means: list[float]
    #: Mean top-minus-bottom bucket return, and its HAC t-stat.
    spread_mean: float
    spread_t_hac: float


def rank_ic(scores: np.ndarray, fwd: np.ndarray, min_names: int) -> np.ndarray:
    """The Spearman correlation of each date (row) over the names finite in
    both; NaN with fewer than ``min_names`` or no spread."""
    out = np.full(scores.shape[0], np.nan)
    for t in range(scores.shape[0]):
        ok = np.isfinite(scores[t]) & np.isfinite(fwd[t])
        if ok.sum() < min_names:
            continue
        a, b = rankdata(scores[t, ok]), rankdata(fwd[t, ok])
        if a.std() == 0 or b.std() == 0:
            continue
        out[t] = float(np.corrcoef(a, b)[0, 1])
    return out


def mean_se(x: np.ndarray, lags: int) -> tuple[float, float, float, float]:
    """``(mean, std ddof=1, iid se, HAC se)`` of the finite values.

    The HAC se keeps the dates of missing values (RS-28): the lag-``l``
    autocovariance sums only pairs of observed values that are ``l`` dates
    apart, divided by the number of observed dates (Parzen's amplitude-
    modulated series). Dropping the gaps first would pair dates further
    apart than ``l`` and break the overlap :func:`overlap_lags` models.
    With no gaps this is :func:`~stonks.stats.hac.newey_west_se`."""
    ok = np.isfinite(x)
    v = x[ok]
    if v.size < 2:
        return (float(v.mean()) if v.size else math.nan, math.nan, math.nan, math.nan)
    return (
        float(v.mean()),
        float(v.std(ddof=1)),
        newey_west_se(v, 0),
        _gap_aware_hac_se(x, lags) if not ok.all() else newey_west_se(v, lags),
    )


def _gap_aware_hac_se(x: np.ndarray, lags: int) -> float:
    ok = np.isfinite(x)
    n = int(ok.sum())
    d = np.where(ok, x - x[ok].mean(), 0.0)
    n_lags = min(max(int(lags), 0), len(x) - 1)
    s = float(d @ d) / n
    for lag in range(1, n_lags + 1):
        s += 2 * (1 - lag / (n_lags + 1)) * float(d[lag:] @ d[:-lag]) / n
    return math.sqrt(max(s, 0.0) / n)


def ratio(a: float, b: float) -> float:
    """``a / b``; a non-zero ``a`` over a zero spread is infinitely sure."""
    if not (math.isfinite(a) and math.isfinite(b)) or b < 0:
        return math.nan
    if b == 0:
        return math.copysign(math.inf, a) if a != 0 else math.nan
    return a / b


def overlap_lags(horizon: int, every_bars: int) -> int:
    """How many earlier samples' returns over ``horizon`` bars overlap one
    taken every ``every_bars`` bars: the lags of its HAC standard error."""
    return max(0, math.ceil(horizon / every_bars) - 1)


def bucket_returns(
    scores: np.ndarray, fwd: np.ndarray, n_quantiles: int, min_names: int
) -> np.ndarray:
    """Dates by ``n_quantiles`` mean forward return per score bucket (NaN
    rows where too few names have both)."""
    out = np.full((scores.shape[0], n_quantiles), np.nan)
    need = max(n_quantiles, min_names)
    for t in range(scores.shape[0]):
        ok = np.isfinite(scores[t]) & np.isfinite(fwd[t])
        if ok.sum() < need:
            continue
        shares = bucket_shares(scores[t, ok], n_quantiles)
        out[t] = fwd[t, ok] @ shares / shares.sum(axis=0)
    return out


def horizon_ic(
    scores: np.ndarray,
    fwd: np.ndarray,
    horizon: int,
    *,
    every_bars: int,
    n_quantiles: int,
    min_names: int,
) -> tuple[HorizonIC, np.ndarray]:
    """The figures of one horizon, and the IC of each date."""
    lags = overlap_lags(horizon, every_bars)
    ic = rank_ic(scores, fwd, min_names)
    mean, std, se_iid, se_hac = mean_se(ic, lags)
    valid = ic[np.isfinite(ic)]
    q = bucket_returns(scores, fwd, n_quantiles, min_names)
    spread_mean, _, _, spread_se = mean_se(q[:, -1] - q[:, 0], lags)
    summary = HorizonIC(
        horizon=horizon,
        n_dates=int(valid.size),
        mean_ic=mean,
        ic_std=std,
        icir=ratio(mean, std),
        hit_rate=float((valid > 0).mean()) if valid.size else math.nan,
        se_iid=se_iid,
        se_hac=se_hac,
        hac_lags=lags,
        t_stat_hac=ratio(mean, se_hac),
        quantile_means=[
            float(np.nanmean(q[:, k])) if np.isfinite(q[:, k]).any() else math.nan
            for k in range(n_quantiles)
        ],
        spread_mean=spread_mean,
        spread_t_hac=ratio(spread_mean, spread_se),
    )
    return summary, ic


def turnover(scores: np.ndarray, n_quantiles: int, min_names: int) -> tuple[float, float]:
    """``(1 - mean rank autocorrelation, mean top-bucket replacement)``
    between consecutive dates with enough scored names."""
    corr: list[float] = []
    replaced: list[float] = []
    prev: np.ndarray | None = None
    for row in scores:
        if np.isfinite(row).sum() < max(min_names, n_quantiles):
            continue
        if prev is not None:
            c = rank_ic(prev[None, :], row[None, :], min_names)[0]
            if math.isfinite(c):
                corr.append(c)
            replaced.append(1.0 - _overlap(_top(prev, n_quantiles), _top(row, n_quantiles)))
        prev = row
    return (
        1.0 - float(np.mean(corr)) if corr else math.nan,
        float(np.mean(replaced)) if replaced else math.nan,
    )


def _top(row: np.ndarray, n_quantiles: int) -> np.ndarray:
    """Each name's share of the top bucket, 0 for a name with no score."""
    out = np.zeros(len(row))
    known = np.isfinite(row)
    out[known] = bucket_shares(row[known], n_quantiles)[:, -1]
    return out


def _overlap(before: np.ndarray, after: np.ndarray) -> float:
    """The part of ``after`` that ``before`` held already."""
    size = float(after.sum())
    return float(np.minimum(before, after).sum()) / size if size else 1.0
