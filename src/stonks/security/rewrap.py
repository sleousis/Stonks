"""Re-wrap every sealed secret under the active master key (REQ-ACCT-SEC-2).

Rotation in three steps, see docs/security.md:

1. Add a new key in front of ``STONKS_SECRET_KEYS`` (it seals from now on,
   the old one still opens) and restart.
2. Run ``stonks security rewrap``: every secret sealed under an older key is
   opened and sealed again under the new one. :func:`rewrap` is that step.
3. Once the report lists only the new key, drop the old one.

Which columns hold sealed secrets is a registry: each module of
:mod:`stonks.security.sealed_columns` declares one :class:`SealedColumn`
as ``COLUMN``, so a new sealed column is one new module.

A secret no key in the ring opens (a lost key, a damaged row) is counted as
failed and left as it is; the others still move. Nothing here logs or
returns a secret.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.security.crypto import Sealed, SecretBox, SecretBoxError
from stonks.store.state import SqliteState

#: The audit action of a re-wrap that changed something.
AUDIT_ACTION = "security.secrets_rewrapped"


@dataclass(frozen=True)
class SealedColumn:
    """One table column that holds :class:`SecretBox` tokens."""

    #: Short name for the report (``second_factor``, ``broker_credentials``).
    name: str
    table: str
    #: The primary key column, used to write a row back.
    key: str
    #: The column holding the sealed token.
    value: str
    #: The associated data the token was sealed with, from its row.
    aad: Callable[[Mapping[str, Any]], str]
    #: A column that mirrors the token's key id, kept in step.
    key_id_column: str | None = None
    #: A column stamped with the time of the re-wrap.
    rotated_at_column: str | None = None


@dataclass(frozen=True)
class ColumnReport:
    name: str
    #: Sealed again under the active key (or would be, in a dry run).
    rewrapped: int
    #: Already under the active key.
    current: int
    #: No key in the ring opens it; left as it is.
    failed: int
    #: Tokens per key id once the pass is done.
    by_key: Mapping[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class RewrapReport:
    active_key_id: str
    columns: list[ColumnReport]
    dry_run: bool = False

    @property
    def rewrapped(self) -> int:
        return sum(c.rewrapped for c in self.columns)

    @property
    def current(self) -> int:
        return sum(c.current for c in self.columns)

    @property
    def failed(self) -> int:
        return sum(c.failed for c in self.columns)

    @property
    def keys_in_use(self) -> set[str]:
        """Key ids still sealing at least one secret. A key not in this set
        can be dropped from ``STONKS_SECRET_KEYS``."""
        return {key for c in self.columns for key, n in c.by_key.items() if n}


def sealed_columns() -> list[SealedColumn]:
    """Every registered sealed column, sorted by name."""
    from stonks.core.discovery import public_modules
    from stonks.security import sealed_columns as package

    found = [getattr(m, "COLUMN", None) for m in public_modules(package)]
    return sorted((c for c in found if isinstance(c, SealedColumn)), key=lambda c: c.name)


def rewrap(
    state: SqliteState,
    box: SecretBox,
    *,
    actor: str,
    dry_run: bool = False,
    columns: Iterable[SealedColumn] | None = None,
    now: datetime | None = None,
) -> RewrapReport:
    """Seal every secret again under ``box``'s active key. One transaction
    per column; one audit row when anything changed (none in a dry run)."""
    stamp = (now or SYSTEM_CLOCK.now()).astimezone(UTC).isoformat(timespec="seconds")
    reports = [
        _rewrap_column(state, box, column, dry_run=dry_run, stamp=stamp)
        for column in (list(columns) if columns is not None else sealed_columns())
    ]
    report = RewrapReport(box.active_key_id, reports, dry_run)
    if report.rewrapped and not dry_run:
        from stonks.accounts.audit import AuditLog

        AuditLog(state).record(
            actor,
            AUDIT_ACTION,
            "secret_box",
            box.active_key_id,
            details={
                "rewrapped": report.rewrapped,
                "failed": report.failed,
                "columns": {c.name: c.rewrapped for c in reports},
            },
        )
    return report


def _rewrap_column(
    state: SqliteState, box: SecretBox, column: SealedColumn, *, dry_run: bool, stamp: str
) -> ColumnReport:
    rewrapped = current = failed = 0
    keys: Counter[str] = Counter()
    # Read under the write lock: the running app may store a new secret
    # meanwhile, and the old one must not be written over it.
    with state.transaction():
        rows = state.sql(f"SELECT * FROM {column.table} WHERE {column.value} IS NOT NULL")
        for row in rows:
            try:
                sealed = Sealed.parse(row[column.value])
            except SecretBoxError:
                failed += 1
                continue
            if not box.needs_rotation(sealed):
                current += 1
                keys[sealed.key_id] += 1
                continue
            try:
                fresh = box.rotate(sealed, aad=column.aad(dict(row)))
            except SecretBoxError:
                failed += 1
                keys[sealed.key_id] += 1
                continue
            rewrapped += 1
            if dry_run:
                keys[sealed.key_id] += 1
                continue
            keys[fresh.key_id] += 1
            _write(state, column, row[column.key], fresh, stamp)
    return ColumnReport(column.name, rewrapped, current, failed, dict(keys))


def _write(state: SqliteState, column: SealedColumn, key: Any, fresh: Sealed, stamp: str) -> None:
    sets = [f"{column.value} = ?"]
    params: list[Any] = [fresh.token]
    if column.key_id_column:
        sets.append(f"{column.key_id_column} = ?")
        params.append(fresh.key_id)
    if column.rotated_at_column:
        sets.append(f"{column.rotated_at_column} = ?")
        params.append(stamp)
    state.execute(
        f"UPDATE {column.table} SET {', '.join(sets)} WHERE {column.key} = ?",
        [*params, key],
    )
