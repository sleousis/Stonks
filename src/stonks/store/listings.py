"""What was listed on an exchange on a past day (REQ-DATA-UNI-8, P14).

``instruments`` holds today's profile of every name, dead ones included. A
list of the names alive today, used for a past date, leaves out everything
that died since. :func:`listed_on` answers for the day itself, with the rule
the ``exchange`` universes use:

- a name is listed from its ``ipo_date``, else from its first daily bar;
- it stays listed up to the day before its ``delisted_date``. A name marked
  delisted with no date stays up to its last daily bar, and with no daily bar
  up to the day its profile was last written;
- a name with no date and no daily bar is kept when nothing says it was gone,
  and its ``listed_from`` is null, so a reader can tell a known listing from
  an assumed one.

``exchange`` matches the stored venue (``NYSE``) or the exchange code at the
end of the ticker (``US`` in ``AAPL.US``), in any case.

On a Parquet lake the first and last bars come from the ``bar_series`` index.
Without a ready index the bars are not read, because listing every file of a
full store takes minutes, and such names count as undated.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from datetime import date
from typing import TYPE_CHECKING, Any

import pandas as pd

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_INDEX_SPANS = "SELECT ticker, first_bar, last_bar FROM bar_series WHERE interval = '1d'"
_TABLE_SPANS = (
    "SELECT ticker, MIN(timestamp) AS first_bar, MAX(timestamp) AS last_bar"
    " FROM bars WHERE interval = '1d' GROUP BY ticker"
)
_NO_SPANS = (
    "SELECT CAST(NULL AS VARCHAR) AS ticker, CAST(NULL AS TIMESTAMP) AS first_bar,"
    " CAST(NULL AS TIMESTAMP) AS last_bar WHERE false"
)


def _spans_sql(lake: DuckDBLake) -> str:
    if lake.bar_series_ready():
        return _INDEX_SPANS
    return _TABLE_SPANS if lake.bar_backend == "duckdb" else _NO_SPANS


def traded_since(
    lake: DuckDBLake, market: str, days: Sequence[date], daily: Collection[str]
) -> list[tuple[int, int]]:
    """How many names of ``market`` (the code at the end of a ticker) have a
    daily bar on or after each of ``days``: those in ``daily`` and the rest.
    All zero on a Parquet lake with no ready index, where the bars are not
    read (module doc)."""
    if not days:
        return []
    params: list[Any] = [sorted(set(daily))]
    spans = _INDEX_SPANS
    if not lake.bar_series_ready():
        if lake.bar_backend != "duckdb":
            return [(0, 0) for _ in days]
        spans = (
            "SELECT ticker, MAX(timestamp) AS last_bar FROM bars"
            " WHERE interval = '1d' AND timestamp >= ? GROUP BY ticker"
        )
        params.append(min(days))
    counts = ", ".join(
        f"COUNT(*) FILTER (daily AND last_bar >= ?) AS d{i},"
        f" COUNT(*) FILTER (NOT daily AND last_bar >= ?) AS o{i}"
        for i in range(len(days))
    )
    frame = lake.sql(
        f"SELECT {counts} FROM (SELECT ticker, ticker = ANY(?) AS daily, last_bar FROM ({spans}))"
        " WHERE upper(CASE WHEN contains(ticker, '.') THEN string_split(ticker, '.')[-1]"
        " ELSE 'US' END) = ?",
        [*(d for day in days for d in (day, day)), *params, market.upper()],
    )
    row = frame.iloc[0]
    return [(int(row[f"d{i}"]), int(row[f"o{i}"])) for i in range(len(days))]


def _listed_sql(lake: DuckDBLake, exchange: str | None) -> tuple[str, list[Any]]:
    """Every instrument of ``exchange`` with ``listed_from`` and
    ``listed_until`` (the first day it was no longer listed, or null)."""
    where, params = "", []
    if exchange is not None:
        where = (
            " WHERE (upper(coalesce(i.exchange, '')) = upper(?)"
            " OR (contains(i.id, '.') AND upper(string_split(i.id, '.')[-1]) = upper(?)))"
        )
        params = [exchange.strip(), exchange.strip()]
    sql = f"""
        SELECT i.id, i.name, i.asset_class, i.exchange, i.currency, i.security_type,
               coalesce(i.ipo_date, CAST(s.first_bar AS DATE)) AS listed_from,
               coalesce(
                   i.delisted_date,
                   CASE WHEN coalesce(i.is_delisted, false) THEN
                       coalesce(CAST(s.last_bar AS DATE) + 1, CAST(i.updated_at AS DATE))
                   END
               ) AS listed_until
          FROM instruments i LEFT JOIN ({_spans_sql(lake)}) s ON s.ticker = i.id{where}
    """
    return sql, params


def listed_on(
    lake: DuckDBLake,
    as_of: date,
    *,
    exchange: str | None = None,
    limit: int | None = None,
    offset: int = 0,
) -> tuple[pd.DataFrame, int]:
    """One page of the instruments listed on ``as_of`` by id, names delisted
    since included, and how many there are in all (see the module doc)."""
    inner, params = _listed_sql(lake, exchange)
    base = (
        f"FROM ({inner}) l WHERE (listed_from IS NULL OR listed_from <= ?)"
        " AND (listed_until IS NULL OR listed_until > ?)"
    )
    args = [*params, as_of, as_of]
    total = int(lake.sql(f"SELECT COUNT(*) AS n {base}", args)["n"].iloc[0])
    sql = f"SELECT * {base} ORDER BY id"
    if limit is not None:
        sql = f"SELECT * {base} ORDER BY id LIMIT ? OFFSET ?"
        args += [int(limit), int(offset)]
    frame = lake.sql(sql, args)
    for col in ("listed_from", "listed_until"):
        frame[col] = [None if pd.isna(v) else pd.Timestamp(v).date() for v in frame[col]]
    return frame, total
