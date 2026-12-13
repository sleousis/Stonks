"""Restores of a lake (lake migration 031, REQ-DATA-GOV-7).

A restore from a backup puts older data back, so a lab result scored
before it, or on it, may not reproduce later. The restore writes one
``lake_restores`` row into the lake it restored. The mark travels with the
file. Lab runs and ticks record the newest mark, and ``stonks lab verify``
names it next to a drift.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import duckdb


@dataclass(frozen=True)
class RestoreMark:
    backup_id: str
    restored_at: datetime
    #: When the backup was taken (``None``: the copy does not say).
    backup_at: datetime | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "backup_id": self.backup_id,
            "backup_at": self.backup_at.isoformat() if self.backup_at else None,
            "restored_at": self.restored_at.isoformat(),
        }


def _naive(value: datetime) -> datetime:
    return value if value.tzinfo is None else value.astimezone(UTC).replace(tzinfo=None)


def record(
    con: duckdb.DuckDBPyConnection,
    backup_id: str,
    *,
    restored_at: datetime,
    backup_at: datetime | None,
) -> None:
    con.execute(
        "INSERT OR REPLACE INTO lake_restores (restored_at, backup_id, backup_at) VALUES (?, ?, ?)",
        [_naive(restored_at), backup_id, None if backup_at is None else _naive(backup_at)],
    )


def last(con: duckdb.DuckDBPyConnection) -> RestoreMark | None:
    """The newest restore, ``None`` when the lake was never restored (or is
    older than the table)."""
    try:
        row = con.execute(
            "SELECT backup_id, restored_at, backup_at FROM lake_restores"
            " ORDER BY restored_at DESC LIMIT 1"
        ).fetchone()
    except duckdb.CatalogException:
        return None
    if row is None:
        return None
    backup_id, restored_at, backup_at = row
    return RestoreMark(
        str(backup_id),
        restored_at.replace(tzinfo=UTC),
        None if backup_at is None else backup_at.replace(tzinfo=UTC),
    )


def restore_of(lake: Any) -> dict[str, Any] | None:
    """The newest restore of ``lake`` as a plain dict for a run's record.
    ``None`` for a never restored lake and for anything that is no lake."""
    reader = getattr(lake, "last_restore", None)
    mark = reader() if callable(reader) else None
    return mark.as_dict() if isinstance(mark, RestoreMark) else None
