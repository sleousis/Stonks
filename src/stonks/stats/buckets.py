"""Equal-count buckets by rank, the same for names with the same value.

The one bucket rule of tear sheets, signal checks and rank tests. ``N``
values sorted from low to high fill ``n`` buckets: rank ``r`` (from 0) goes
to bucket ``r * n // N``. Names with equal values cover a range of ranks,
and which of them comes first says nothing. So each one gets the same
share of every bucket that range covers, and no result depends on the
order the names are listed in. Without ties a share is 0 or 1.
"""

from __future__ import annotations

import numpy as np

__all__ = ["bucket_labels", "bucket_shares", "tied_buckets", "tied_dates", "tied_note"]


def _rank_ranges(values: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """``(first, end, group)``: the ranks ``first`` up to before ``end`` of
    each distinct value, and the distinct value each name has."""
    _, group, count = np.unique(values, return_inverse=True, return_counts=True)
    end = np.cumsum(count)
    return end - count, end, group


def bucket_shares(values: np.ndarray, n: int) -> np.ndarray:
    """``len(values)`` by ``n`` shares, lowest values first (module doc).
    ``values`` are finite. Each row adds up to 1."""
    first, end, group = _rank_ranges(values)
    # bucket q holds the ranks r with q <= r * n / N < q + 1
    edges = -(-np.arange(n + 1) * len(values) // n)
    covered = np.minimum(end[:, None], edges[1:]) - np.maximum(first[:, None], edges[:-1])
    shares = np.clip(covered, 0, None) / (end - first)[:, None]
    return shares[group]


def bucket_labels(values: np.ndarray, n: int) -> np.ndarray:
    """One bucket per value, 0 for the lowest: tied values all go to the
    bucket of their mean rank."""
    first, end, group = _rank_ranges(values)
    return ((first + end - 1) * n // (2 * len(values)))[group]


def tied_buckets(shares: np.ndarray) -> bool:
    """Whether too few distinct values filled the buckets: at least one
    bucket holds nothing but names shared with another bucket."""
    whole = (shares == 1.0).any(axis=0)
    return bool((~whole & (shares > 0.0).any(axis=0)).any())


def tied_dates(scores: np.ndarray, n_quantiles: int, min_names: int) -> int:
    """Dates on which a bucket held only tied names it shares with another
    one, among those with enough scored names for buckets at all."""
    count = 0
    for row in scores:
        known = row[np.isfinite(row)]
        if len(known) >= max(n_quantiles, min_names):
            count += tied_buckets(bucket_shares(known, n_quantiles))
    return count


def tied_note(tied: int, dates: int) -> str:
    """The sentence a result with ``tied`` :func:`tied_dates` carries."""
    return (
        f"On {tied} of {dates} dates too few different values filled the buckets. "
        "Names with the same value share the buckets between them, "
        "so read the gaps between buckets with care."
    )
