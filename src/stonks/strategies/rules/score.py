"""All names of one day against each other (REQ-FLOW-BLOCK-3).

A score is the place of a name among the names a strategy may choose from on
the day, on a scale a person can read: ``place`` runs from just above 0 (the
lowest) to 1 (the highest), ``distance`` says how many usual spreads a name
sits from the average of the day, below 0 or above it. A name with no value
that day is skipped: it gets no score and moves nobody else's.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Literal, get_args

import numpy as np
import pandas as pd

__all__ = ["FRESH_DAYS", "ScoreHow", "is_recent", "score_day", "score_panel"]

ScoreHow = Literal["place", "distance"]
SCORE_HOWS: tuple[ScoreHow, ...] = get_args(ScoreHow)

#: A name whose last bar is older than this many calendar days has stopped
#: trading: its frozen value is no value of the day.
FRESH_DAYS = 10


def is_recent(bar: np.datetime64, decision: np.datetime64) -> bool:
    return bool(decision - bar <= np.timedelta64(timedelta(days=FRESH_DAYS + 1)))


def score_day(values: Mapping[str, float], how: ScoreHow) -> dict[str, float]:
    """The score of every name with a value."""
    names = [t for t, v in values.items() if np.isfinite(v)]
    row = np.array([[values[t] for t in names]], dtype=float)
    if not names:
        return {}
    return dict(zip(names, (float(v) for v in score_panel(row, how)[0]), strict=True))


def score_panel(panel: np.ndarray, how: ScoreHow) -> np.ndarray:
    """The scores of a ``(days, names)`` panel, each day on its own. The
    known values of a day are put in order first, so the order of the names
    never changes a sum."""
    out = np.full(panel.shape, np.nan)
    if panel.size == 0:
        return out
    if how == "place":
        ranked = pd.DataFrame(np.where(np.isfinite(panel), panel, np.nan)).rank(axis=1, pct=True)
        return ranked.to_numpy(dtype=float)
    for i, row in enumerate(panel):
        known = np.isfinite(row)
        values = np.sort(row[known])
        if len(values) < 2 or values[0] == values[-1]:
            continue
        spread = values.std()
        if spread > 0:
            out[i, known] = (row[known] - values.mean()) / spread
    return out


def aligned(
    stamps: Sequence[np.ndarray], series: Sequence[np.ndarray], days: np.ndarray
) -> np.ndarray:
    """``(days, names)``: each name's value on its last bar by each day,
    unknown when that bar is too old (:func:`is_recent`)."""
    out = np.full((len(days), len(stamps)), np.nan)
    old = np.timedelta64(timedelta(days=FRESH_DAYS + 1))
    for j, (at, values) in enumerate(zip(stamps, series, strict=True)):
        if not len(at):
            continue
        row = np.searchsorted(at, days, side="right") - 1
        there = row >= 0
        there[there] &= days[there] - at[row[there]] <= old
        out[there, j] = values[row[there]]
    return out
