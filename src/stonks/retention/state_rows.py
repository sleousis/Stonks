"""Pruning dated rows of the state file, shared by the rules that do it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from stonks.retention.base import PROTECTED_TABLES, RetentionContext

if TYPE_CHECKING:
    from stonks.store.state import SqliteState

#: Rows removed per write. Each batch is its own short transaction, so a
#: first run over a long history never keeps the tick or an order waiting.
BATCH_ROWS = 5_000


def delete_in_batches(
    state: SqliteState,
    table: str,
    due: str,
    params: Sequence[Any],
    *,
    dependents: Mapping[str, str] | None = None,
    batch: int = BATCH_ROWS,
) -> dict[str, int]:
    """Delete the rows of ``table`` that match ``due``, ``batch`` at a time,
    each with the rows that point to it: ``dependents`` maps a table to the
    column that holds the row's integer id. Returns the count per table."""
    out = {table: 0, **dict.fromkeys(dependents or {}, 0)}
    while True:
        with state.transaction():
            rows = state.sql(
                f"SELECT rowid AS id FROM {table} WHERE {due} LIMIT {batch}", list(params)
            )
            ids = [int(r["id"]) for r in rows]
            marks = ",".join("?" * len(ids))
            for name, column in [*(dependents or {}).items(), (table, "rowid")]:
                if ids:
                    gone = state.execute(f"DELETE FROM {name} WHERE {column} IN ({marks})", ids)
                    out[name] += max(0, int(gone.rowcount or 0))
        if len(ids) < batch:
            return out


def prune_state_rows(
    ctx: RetentionContext, table: str, due: str, cutoff: str | Sequence[Any]
) -> int:
    """Delete the rows of ``table`` that match ``due``, an SQL condition in
    which every ``?`` is ``cutoff`` (or the next of the values given). A row
    whose date is NULL never matches. Returns the count. A dry run only
    counts."""
    if table in PROTECTED_TABLES or table == "audit_log":
        raise ValueError(f"{table} may not be pruned")
    assert ctx.state is not None
    params = [cutoff] * due.count("?") if isinstance(cutoff, str) else list(cutoff)
    if ctx.dry_run:
        row = ctx.state.sql(f"SELECT COUNT(*) AS n FROM {table} WHERE {due}", params)[0]
        return int(row["n"])
    return delete_in_batches(ctx.state, table, due, params)[table]
