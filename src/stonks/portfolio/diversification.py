"""Diversification diagnostics (BL-44, principle P33: count bets, not
positions).

- :func:`risk_contributions`: each name's share of portfolio variance,
  ``w_i (Σw)_i / w'Σw``.
- :func:`effective_number_of_bets`: Meucci's ENB over principal
  components. With ``Σ = E Λ E'`` the book's exposure to component ``k`` is
  ``(E'w)_k``, its variance share ``p_k = (E'w)_k**2 λ_k / w'Σw`` and
  ``ENB = exp(-Σ p_k ln p_k)``. It is ``N`` for ``N`` equal uncorrelated
  bets and 1 when every name loads on one factor. It jumps, though: ten equal
  holdings with a likeness of 0.001 already count as one, because all of them
  sit on the first component. So a person is shown the next one.
- :func:`independent_bets`: the square of the diversification ratio
  (Choueifaty, Froidure and Reynier 2013), ``(Σ |w_i| σ_i)² / w'Σw``. It is
  ``N`` for ``N`` equal unrelated holdings, 1 when they move as one, and
  moves smoothly in between: ``N / (1 + (N - 1) ρ)`` for one likeness ``ρ``.
- :func:`component_shares`: the same split as :func:`risk_contributions`
  from each part's own series of gains and losses, for parts that are not a
  plain weight times a price (the rest of a fund).
"""

from __future__ import annotations

import math

import numpy as np


def _check(weights: np.ndarray, cov: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    w = np.asarray(weights, dtype=float).ravel()
    c = np.atleast_2d(np.asarray(cov, dtype=float))
    if c.shape != (w.size, w.size):
        raise ValueError(f"weights of length {w.size} don't match a {c.shape} covariance")
    return w, 0.5 * (c + c.T)


def risk_contributions(weights: np.ndarray, cov: np.ndarray) -> np.ndarray:
    """Fraction of portfolio variance from each name (sums to 1). All zeros
    when the book has no variance."""
    w, c = _check(weights, cov)
    variance = float(w @ c @ w)
    if variance <= 0:
        return np.zeros_like(w)
    return w * (c @ w) / variance


def effective_number_of_bets(weights: np.ndarray, cov: np.ndarray) -> float:
    """Meucci's effective number of bets (0.0 for a book with no variance)."""
    w, c = _check(weights, cov)
    values, vectors = np.linalg.eigh(c)
    exposures = vectors.T @ w
    contributions = exposures**2 * np.clip(values, 0.0, None)
    total = contributions.sum()
    if total <= 0 or not math.isfinite(total):
        return 0.0
    p = contributions / total
    p = p[p > 1e-15]
    return float(math.exp(-(p * np.log(p)).sum()))


def independent_bets(weights: np.ndarray, cov: np.ndarray) -> float:
    """How many equal, unrelated holdings would spread risk as well as this
    book does. Never more than the holdings it has (a hedge would push the
    formula past them), and 0.0 for a book with no variance."""
    w, c = _check(weights, cov)
    variance = float(w @ c @ w)
    alone = np.abs(w) * np.sqrt(np.clip(np.diag(c), 0.0, None))
    held = int(np.count_nonzero(alone))
    # a perfect hedge leaves a rounding error, not a variance
    if held == 0:
        return 0.0
    if variance <= 1e-15 * float(alone.sum()) ** 2:
        return float(held)
    return min(float(alone.sum()) ** 2 / variance, float(held))


def component_shares(parts: np.ndarray) -> np.ndarray:
    """Share of the total's variance from each column of ``parts`` (rows are
    days, and the row sums are the book's returns). Sums to 1, or is all
    zeros when the total never moves."""
    x = np.atleast_2d(np.asarray(parts, dtype=float))
    centred = x - x.mean(axis=0)
    total = centred.sum(axis=1)
    variance = float(total @ total)
    if variance <= 0:
        return np.zeros(x.shape[1])
    return centred.T @ total / variance
