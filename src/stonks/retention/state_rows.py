"""Pruning dated rows of the state file, shared by the rules that do it."""

from __future__ import annotations

from stonks.retention.base import PROTECTED_TABLES, RetentionContext


def prune_state_rows(ctx: RetentionContext, table: str, due: str, cutoff: str) -> int:
    """Delete the rows of ``table`` that match ``due``, an SQL condition in
    which every ``?`` is ``cutoff``. A row whose date is NULL never matches.
    Returns the count. A dry run only counts."""
    if table in PROTECTED_TABLES or table == "audit_log":
        raise ValueError(f"{table} may not be pruned")
    assert ctx.state is not None
    params = [cutoff] * due.count("?")
    if ctx.dry_run:
        row = ctx.state.sql(f"SELECT COUNT(*) AS n FROM {table} WHERE {due}", params)[0]
        return int(row["n"])
    return int(ctx.state.execute(f"DELETE FROM {table} WHERE {due}", params).rowcount or 0)
