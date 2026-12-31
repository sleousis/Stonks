"""The one writer of ``<table>_versions`` twins (P12): what a revisable row
said, and since when Stonks knew it.

The rules are the same for every versioned table:

- a row that says what the version known at ``known_at`` already says adds
  no version;
- a version already stamped ``known_at`` is replaced;
- a stamp older than a row's newest version (a replay, a restore) lands in
  its place in time. The table keeps the newest version, so it stays the
  latest view, and nothing learned later leaks into the older version.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import TYPE_CHECKING

import pandas as pd

from stonks.frames import columns, rows

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake


def upsert_versioned(
    lake: DuckDBLake,
    df: pd.DataFrame,
    *,
    table: str,
    cols: tuple[str, ...],
    pk: tuple[str, ...],
    known_at: datetime,
    nulls_overwrite: bool = False,
    unversioned: tuple[str, ...] = (),
    extra: Mapping[str, str] | None = None,
) -> int:
    """Upsert ``df`` into ``table`` (``DuckDBLake._upsert``, which explains
    ``nulls_overwrite``) and record each row that changed in
    ``<table>_versions``, stamped ``known_at``. Returns how many rows it
    took, a key given twice counted once.

    ``unversioned`` columns of ``cols`` are not part of a version. ``extra``
    maps further columns of the versions table to SQL over the row ``t``."""
    if df.empty:
        return 0
    versions = f"{table}_versions"
    batch = columns(df, cols).drop_duplicates(subset=list(pk), keep="last")
    said = tuple(c for c in cols if c not in unversioned)
    with lake.transaction():
        late = is_late(lake, batch, versions=versions, pk=pk, known_at=known_at)
        now, before = rows(batch, ~late), rows(batch, late)
        if not now.empty:
            lake._upsert(now, table=table, cols=cols, pk=pk, nulls_overwrite=nulls_overwrite)
            record_current(
                lake, now, current=table, versions=versions, cols=said, pk=pk,
                known_at=known_at, extra=extra,
            )  # fmt: skip
        if not before.empty:
            record_late(
                lake, before, versions=versions, cols=said, pk=pk,
                known_at=known_at, nulls_overwrite=nulls_overwrite, extra=extra,
            )  # fmt: skip
    return len(batch)


def is_late(
    lake: DuckDBLake,
    batch: pd.DataFrame,
    *,
    versions: str,
    pk: tuple[str, ...],
    known_at: datetime,
) -> pd.Series:
    """Which rows of ``batch`` have a version newer than ``known_at``."""
    keys = columns(batch, pk).assign(_row=range(len(batch)))
    with lake._registered(keys, "_keys"):
        found = lake.con.execute(
            f"SELECT DISTINCT k._row FROM {versions} v JOIN _keys k ON {_match(lake, versions, pk)}"
            " WHERE v.known_at > CAST(? AS TIMESTAMP)",
            [known_at],
        ).fetchall()
    late = {int(row[0]) for row in found}
    return pd.Series([i in late for i in range(len(batch))], index=batch.index, dtype=bool)


def record_current(
    lake: DuckDBLake,
    keys: pd.DataFrame,
    *,
    current: str,
    versions: str,
    cols: tuple[str, ...],
    pk: tuple[str, ...],
    known_at: datetime,
    extra: Mapping[str, str] | None = None,
) -> None:
    """Append the rows of ``current`` (a table, or a query in brackets) named
    by ``keys`` to ``versions``. None of them may be late (:func:`is_late`)."""
    names, values = _row(cols, known_at, extra)
    with lake._registered(columns(keys, pk).drop_duplicates(), "_keys"):
        _drop_stamp(lake, versions, pk, known_at)
        lake.con.execute(
            f"""
            INSERT INTO {versions} ({names})
            SELECT {values}
              FROM {current} t
             WHERE EXISTS (SELECT 1 FROM _keys k WHERE {_match(lake, versions, pk, "t")})
               AND NOT EXISTS (
                    SELECT 1 FROM ({_known(lake, versions, pk)}) v
                     WHERE {_same(cols)})
            """,
            [known_at],
        )


def record_late(
    lake: DuckDBLake,
    batch: pd.DataFrame,
    *,
    versions: str,
    cols: tuple[str, ...],
    pk: tuple[str, ...],
    known_at: datetime,
    nulls_overwrite: bool = False,
    extra: Mapping[str, str] | None = None,
) -> None:
    """Put the rows of ``batch`` into ``versions`` at ``known_at``, a time
    before their newest version. A NULL is filled from the version known at
    that time, never from a later one, unless ``nulls_overwrite``."""
    types = lake._column_types(versions)
    names, values = _row(cols, known_at, extra)
    merged = ", ".join(
        f"CAST(k.{c} AS {types[c]}) AS {c}"
        if nulls_overwrite or c in pk
        else f"COALESCE(CAST(k.{c} AS {types[c]}), v.{c}) AS {c}"
        for c in cols
    )
    with lake._registered(columns(batch, cols), "_keys"):
        lake.con.execute(
            f"CREATE OR REPLACE TEMP TABLE _late_rows AS SELECT {merged} FROM _keys k"
            f" LEFT JOIN ({_known(lake, versions, pk)}) v ON {_match(lake, versions, pk)}",
            [known_at],
        )
        _drop_stamp(lake, versions, pk, known_at)
        lake.con.execute(
            f"""
            INSERT INTO {versions} ({names})
            SELECT {values}
              FROM _late_rows t
             WHERE NOT EXISTS (
                    SELECT 1 FROM ({_known(lake, versions, pk)}) v
                     WHERE {_same(cols)})
            """,
            [known_at],
        )
        lake.con.execute("DROP TABLE _late_rows")


def _drop_stamp(lake: DuckDBLake, versions: str, pk: tuple[str, ...], known_at: datetime) -> None:
    """Take out what the keys in ``_keys`` said at ``known_at`` itself."""
    lake.con.execute(
        f"DELETE FROM {versions} v WHERE v.known_at = CAST(? AS TIMESTAMP)"
        f" AND EXISTS (SELECT 1 FROM _keys k WHERE {_match(lake, versions, pk)})",
        [known_at],
    )


def _row(
    cols: Sequence[str], known_at: datetime, extra: Mapping[str, str] | None
) -> tuple[str, str]:
    """The columns of a version, and their SQL over the row ``t``."""
    more = {"known_at": stamp_sql(known_at), **(extra or {})}
    return ", ".join((*cols, *more)), ", ".join((*(f"t.{c}" for c in cols), *more.values()))


def stamp_sql(known_at: datetime) -> str:
    """``known_at`` as a SQL literal, for ``extra`` expressions."""
    return f"TIMESTAMP '{known_at.isoformat(sep=' ')}'"


def _known(lake: DuckDBLake, versions: str, pk: tuple[str, ...]) -> str:
    """The version known at one stamp (the one parameter) of each key in the
    registered view ``_keys``."""
    return (
        "SELECT * FROM (SELECT v.*, row_number() OVER"
        f" (PARTITION BY {', '.join(f'v.{c}' for c in pk)} ORDER BY v.known_at DESC) AS rn"
        f" FROM {versions} v WHERE v.known_at <= CAST(? AS TIMESTAMP)"
        f" AND EXISTS (SELECT 1 FROM _keys k WHERE {_match(lake, versions, pk)}))"
        " WHERE rn = 1"
    )


def _match(lake: DuckDBLake, versions: str, pk: tuple[str, ...], row: str = "v") -> str:
    """``k`` (a view over a frame, whose dates are timestamps) and ``row``
    are the same key."""
    types = lake._column_types(versions)
    return " AND ".join(f"CAST(k.{c} AS {types[c]}) = {row}.{c}" for c in pk)


def _same(cols: Sequence[str]) -> str:
    return " AND ".join(f"v.{c} IS NOT DISTINCT FROM t.{c}" for c in cols)
