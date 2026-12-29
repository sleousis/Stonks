"""Sharpe inference on one measured return series, with one rule for all.

:mod:`stonks.stats.sharpe` holds the formulas over plain numbers. The lab's
tests and the sweep apply them to the :class:`~stonks.stats.sharpe.
ReturnMoments` of a return series, and that needs three more decisions,
made here once:

- fewer than :data:`MIN_BARS` returns say nothing;
- the lag-1 autocorrelation of a short series can come out near one, where
  the AR(1) correction blows up, so it is clipped to :data:`RHO_CLIP`;
- a handful of very uneven returns can give a Sharpe variance at or below
  zero, which measures nothing.

Without a value the answer is NaN, never an exception and never a number: a
NaN fails every ``>=`` gate, and a caller says "insufficient data".
"""

from __future__ import annotations

import math

import numpy as np

from stonks.stats.sharpe import ReturnMoments, min_trl, psr, sharpe_variance

__all__ = ["MIN_BARS", "RHO_CLIP", "min_trl_of", "psr_of", "sharpe_se_of"]

#: Fewest returns the moments (skew, kurtosis, autocorrelation) need.
MIN_BARS = 3
#: The lag-1 autocorrelation is clipped to plus or minus this.
RHO_CLIP = 0.95


def _clipped_rho(moments: ReturnMoments) -> float:
    return float(np.clip(moments.rho, -RHO_CLIP, RHO_CLIP))


def _variance(moments: ReturnMoments) -> float:
    """The Sharpe estimate's variance over the series, NaN without one. Its
    sign does not depend on the bar count, so every figure below has a value
    or none has."""
    figures = (moments.sharpe, moments.skew, moments.kurt, moments.rho)
    if moments.n < MIN_BARS or not all(math.isfinite(x) for x in figures):
        return math.nan
    var = sharpe_variance(
        moments.sharpe, moments.n, moments.skew, moments.kurt, _clipped_rho(moments)
    )
    return var if var > 0 else math.nan


def sharpe_se_of(moments: ReturnMoments) -> float:
    """Standard error of the per-bar Sharpe, NaN without a value."""
    return math.sqrt(_variance(moments))


def psr_of(moments: ReturnMoments, sr0: float = 0.0) -> float:
    """Probability that the true per-bar Sharpe beats ``sr0``
    (:func:`~stonks.stats.sharpe.psr`), NaN without a value. With ``sr0`` the
    expected best of the tries it is the deflated Sharpe ratio."""
    if math.isnan(_variance(moments)):
        return math.nan
    return psr(moments.sharpe, sr0, moments.n, moments.skew, moments.kurt, _clipped_rho(moments))


def min_trl_of(moments: ReturnMoments, sr0: float = 0.0) -> float:
    """Bars needed for ``psr_of(...) >= 0.95``
    (:func:`~stonks.stats.sharpe.min_trl`), NaN without a value."""
    if math.isnan(_variance(moments)):
        return math.nan
    return min_trl(moments.sharpe, sr0, moments.skew, moments.kurt, _clipped_rho(moments))
