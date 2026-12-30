"""Longer candles made from the ones a rule decides on (REQ-FLOW-BLOCK-5).

A daily strategy can read a weekly or a monthly candle. It is put together
from the days of the window a decision reads, and counts once a day of the
next week or month is there. So the week a decision stands in is never read,
not even on its last day, and no value moves while a candle is still open.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Literal, get_args

import numpy as np
import pandas as pd

__all__ = ["LONGER", "Longer", "bars_per", "closed_candles", "period_ids"]

Longer = Literal["1w", "1mo"]
LONGER: tuple[Longer, ...] = get_args(Longer)

#: The most days a candle can hold: crypto trades on every one of them.
_MOST: dict[str, int] = {"1w": 7, "1mo": 31}


def bars_per(every: str) -> int:
    return _MOST[every]


def period_ids(stamps: np.ndarray, every: str) -> np.ndarray:
    """The week (from Monday) or month each bar belongs to, as a number."""
    if every == "1mo":
        return stamps.astype("datetime64[M]").astype(np.int64)
    # 1970-01-01 was a Thursday
    return (stamps.astype("datetime64[D]").astype(np.int64) + 3) // 7


def closed_candles(
    ids: np.ndarray, columns: Mapping[str, np.ndarray], most: int
) -> pd.DataFrame | None:
    """The last ``most`` candles that closed before the last bar of a window,
    or ``None`` when there are fewer."""
    end = int(np.searchsorted(ids, ids[-1], side="left")) if len(ids) else 0
    if end == 0:
        return None
    first = np.flatnonzero(np.r_[True, ids[1:end] != ids[: end - 1]])
    if len(first) < most:
        return None
    first = first[-most:]
    last = np.r_[first[1:], end] - 1
    out: dict[str, np.ndarray] = {}
    for name, values in columns.items():
        if name == "open":
            out[name] = values[first]
        elif name == "close":
            out[name] = values[last]
        else:
            how = {"high": np.fmax, "low": np.fmin, "volume": np.add}[name]
            out[name] = how.reduceat(values[:end], first)
    return pd.DataFrame(out)
