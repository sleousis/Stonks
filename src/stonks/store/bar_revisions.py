"""The bar revision log (REQ-DATA-PIT-7, Owner DATA4, P12).

Bars are last write wins. When a later ingest changes a stored bar's open,
high, low, close or volume by more than :data:`TOLERANCE` (relative), the
bar store hands the old and new values to its ``revision_sink`` and the
lake appends them to ``bar_revisions`` with ``known_at``, the run id and
the source. ``adj_close`` is left out: a split or dividend moves every
past ``adj_close``, an adjustment and not a correction.

Each store finds the changed rows where it already reads the old ones: the
DuckDB table joins the batch on its key, the Parquet store compares inside
the partition it rewrites, so no extra file is opened.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd

#: Relative change above which a bar counts as revised.
TOLERANCE = 1e-6

#: The values a revision keeps (old and ``new_*``).
REVISED_COLUMNS: tuple[str, ...] = ("open", "high", "low", "close", "volume")

#: Takes ``ticker, timestamp, interval``, the old values and ``new_*``.
RevisionSink = Callable[[pd.DataFrame], None]


def _changed(column: str, tol: float) -> str:
    o, n = f"o.{column}", f"n.{column}"
    return (
        f"(({o} IS NULL) <> ({n} IS NULL) OR "
        f"abs(CAST({o} AS DOUBLE) - CAST({n} AS DOUBLE)) > "
        f"{tol!r} * greatest(abs(CAST({o} AS DOUBLE)), abs(CAST({n} AS DOUBLE)), 1e-12))"
    )


def changed_rows_sql(old: str, new: str, *, keys: tuple[str, ...], tol: float = TOLERANCE) -> str:
    """SELECT the ``keys``, old values and ``new_*`` values of the rows of
    ``new`` whose stored row in ``old`` differs beyond ``tol``. ``old`` and
    ``new`` are relations usable after FROM."""
    on = " AND ".join(f"o.{k} = n.{k}" for k in keys)
    picked = ", ".join(
        [*(f"n.{k} AS {k}" for k in keys)]
        + [f"o.{c} AS {c}" for c in REVISED_COLUMNS]
        + [f"n.{c} AS new_{c}" for c in REVISED_COLUMNS]
    )
    where = " OR ".join(_changed(c, tol) for c in REVISED_COLUMNS)
    return f"SELECT {picked} FROM {old} o JOIN {new} n ON {on} WHERE {where}"
