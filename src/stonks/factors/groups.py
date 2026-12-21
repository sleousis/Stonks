"""Groups of names for cross-section operators (REQ-LEAD-RANK-3, P12).

- **sector**: the label known on each day, from
  ``instrument_sector_versions`` (lake migration 022). A name without
  versions keeps its static ``instruments.sector``.
- **size**: computed by the SQL itself (:mod:`stonks.factors.sql`) from
  each date's bars, so it needs nothing here.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from stonks.logging import get_logger

__all__ = ["day_index", "sector_labels", "sectors_of", "sectors_on"]

_log = get_logger("stonks.factors.groups")


def sectors_of(lake: Any, tickers: Sequence[str]) -> dict[str, str]:
    """``instruments.sector`` per ticker (static profile data); empty when
    the lake has none."""
    try:
        rows = lake.instrument_sectors(list(tickers))
    except Exception as exc:  # a lake without instruments
        _log.warning("factor.groups.sectors_failed", error=str(exc))
        return {}
    return {
        str(i): str(s)
        for i, s in zip(rows["id"], rows["sector"], strict=True)
        if isinstance(s, str) and s
    }


def day_index(values: Any) -> pd.DatetimeIndex:
    """``values`` as midnight timestamps."""
    return pd.DatetimeIndex(
        pd.DatetimeIndex(pd.to_datetime(values)).to_numpy(dtype="datetime64[D]")
    )


def sector_labels(lake: Any, tickers: Sequence[str], days: pd.DatetimeIndex) -> pd.DataFrame:
    """Days by tickers: the ``sector`` known on each day (P12).

    A day takes the latest version in ``instrument_sector_versions`` seen
    on or before it. The first version of a name counts on earlier days
    too, since it is the oldest label there is. A name with no versions
    (or a lake without the table) keeps its static ``instruments.sector``.
    Empty cells where no label is known."""
    names = list(dict.fromkeys(tickers))
    index = day_index(days)
    out = pd.DataFrame(index=index, columns=pd.Index(names, dtype=object), dtype=object)
    versions: pd.DataFrame = pd.DataFrame()
    reader = getattr(lake, "instrument_sector_versions", None)
    if callable(reader) and names:
        try:
            versions = pd.DataFrame(reader(names))
        except Exception as exc:  # a lake from before migration 022
            _log.warning("factor.groups.sector_versions_failed", error=str(exc))
    seen: set[str] = set()
    if not versions.empty:
        for ticker, rows in versions.groupby("id", sort=False):
            known = day_index(rows["known_at"])
            labels = pd.Series(rows["sector"].to_numpy(dtype=object), index=known)
            labels = labels.loc[~labels.index.duplicated(keep="last")].sort_index()
            at = labels.index.searchsorted(index, side="right") - 1
            values = labels.to_numpy(dtype=object)[np.maximum(at, 0)]
            out[str(ticker)] = [v if isinstance(v, str) and v else None for v in values]
            seen.add(str(ticker))
    rest = [t for t in names if t not in seen]
    if rest:
        for ticker, label in sectors_of(lake, rest).items():
            out[ticker] = label
    return out


def sectors_on(lake: Any, tickers: Sequence[str], day: date | datetime) -> dict[str, str]:
    """Each ticker's sector known on ``day`` (P12, REQ-UNIV-XC-4): the one
    point-in-time sector read for a single date, through
    :func:`sector_labels`. Names with no label are left out."""
    names = list(dict.fromkeys(tickers))
    if not names:
        return {}
    stamp = pd.Timestamp(day.date() if isinstance(day, datetime) else day)
    row = sector_labels(lake, names, pd.DatetimeIndex([stamp])).iloc[0]
    return {str(t): s for t, s in row.items() if isinstance(s, str) and s}
