"""Picking the names a ranking holds (REQ-LEAD-RANK-14, P25).

:func:`select_top_capped` keeps the best ``top_pct`` of the scored names,
like :func:`stonks.strategies.examples.factor_strategy.select_top`, but
holds at most ``max_per_sector`` names of one sector. A name over the cap
gives its place to the next best name of another sector, so the book keeps
its size where it can. A name with no known sector is never capped. Each
kept name keeps its percentile rank among every scored name.

This works at selection, before any order. The risk rule
``sector_cap`` (:mod:`stonks.production.rules.sector_cap`) still cuts
orders later by weight, and never refills.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

__all__ = ["select_top_capped"]

_EPS = 1e-9


def select_top_capped(
    values: Mapping[str, float],
    direction: int,
    top_pct: float,
    sectors: Mapping[str, str | None],
    max_per_sector: int | None,
) -> dict[str, float]:
    """The best ``top_pct`` of ``values`` (at least one place) after
    orienting by ``direction``, at most ``max_per_sector`` per sector
    (``None``: no cap), each mapped to its percentile rank in ``(0, 1]``
    among all scored names. Ties break by ticker."""
    if max_per_sector is not None and max_per_sector < 1:
        raise ValueError("max_per_sector must be at least 1")
    if not values:
        return {}
    ordered = sorted(values, key=lambda t: (-direction * values[t], t))
    n = len(ordered)
    places = max(1, math.ceil(top_pct * n - _EPS))
    held: dict[str, float] = {}
    counts: dict[str, int] = {}
    for i, ticker in enumerate(ordered):
        if len(held) >= places:
            break
        sector = sectors.get(ticker)
        if max_per_sector is not None and sector:
            if counts.get(sector, 0) >= max_per_sector:
                continue
            counts[sector] = counts.get(sector, 0) + 1
        held[ticker] = (n - i) / n
    return held
