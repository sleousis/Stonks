"""How alike factors are: the average correlation of the ranks they give
the same names on the same dates.

Two factors that rank the names the same way are one bet, however different
their formulas read. :func:`likeness_matrix` compares every pair on each
date over the names both know (Spearman's rank correlation, with each
factor's ranks taken over all its own names) and averages the dates.
:func:`alike_groups` puts every factor under the best one that says the
same thing.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

__all__ = ["ALIKE", "alike_groups", "likeness_dates", "likeness_matrix", "rank_rows"]

#: From this likeness on, two factors count as the same bet.
ALIKE = 0.7
#: At most this many dates are compared, evenly spread over the window.
_MAX_DATES = 60
_MIN_DATES = 12
#: At most about this many ranks are held at once (4 bytes each).
_MAX_CELLS = 40_000_000


def likeness_dates(n_dates: int, n_factors: int, n_names: int) -> np.ndarray:
    """The rows to compare: evenly spread, and fewer of them the more
    factors and names there are, so a big bench fits in memory."""
    room = _MAX_CELLS // max(1, n_factors * n_names)
    keep = min(n_dates, max(_MIN_DATES, min(_MAX_DATES, room)))
    if keep <= 0:
        return np.empty(0, dtype=int)
    return np.unique(np.linspace(0, n_dates - 1, keep).round().astype(int))


def rank_rows(values: np.ndarray, direction: int = 1) -> np.ndarray:
    """Each row's values as ranks around 0 (from -0.5 to 0.5), the
    direction's best names highest. No value stays NaN."""
    table = pd.DataFrame(np.where(np.isfinite(values), values, np.nan))
    ranks = (table * direction).rank(axis=1, pct=True) - 0.5
    return ranks.to_numpy(np.float32)


def likeness_matrix(ranks: Sequence[np.ndarray], *, min_names: int = 5) -> np.ndarray:
    """The mean correlation of each pair of ``dates x names`` tables; NaN
    for a pair that never shares ``min_names`` names with different values."""
    k = len(ranks)
    total, dates = np.zeros((k, k)), np.zeros((k, k))
    for t in range(ranks[0].shape[0] if k else 0):
        row = np.stack([r[t] for r in ranks]).astype(np.float64)
        known = np.isfinite(row)
        x, m = np.where(known, row, 0.0), known.astype(np.float64)
        # sums over the names both factors of a pair know
        n = m @ m.T
        safe = np.maximum(n, 1.0)
        sx, sxx = x @ m.T, (x * x) @ m.T
        cov = x @ x.T - sx * sx.T / safe
        var = sxx - sx * sx / safe
        spread = np.sqrt(np.maximum(var, 0.0) * np.maximum(var.T, 0.0))
        ok = (n >= min_names) & (spread > 1e-9)
        total += np.where(ok, cov / np.where(ok, spread, 1.0), 0.0)
        dates += ok
    out = np.full((k, k), np.nan)
    np.divide(total, dates, out=out, where=dates > 0)
    return np.clip(out, -1.0, 1.0)


def alike_groups(
    order: Sequence[int], likeness: np.ndarray, *, at_least: float = ALIKE
) -> list[tuple[int, list[int]]]:
    """``(leader, members)`` for every leader with a member. ``order`` lists
    the factors best first: each joins the leader it is most like, or
    becomes one."""
    groups: dict[int, list[int]] = {}
    for i in order:
        near = [(likeness[i, lead], lead) for lead in groups if likeness[i, lead] >= at_least]
        if near:
            groups[max(near, key=lambda pair: pair[0])[1]].append(i)
        else:
            groups[i] = []
    return [(lead, members) for lead, members in groups.items() if members]
