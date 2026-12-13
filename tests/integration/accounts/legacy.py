"""Build a state database as it was before the accounts migration (010), to
test the upgrade path of an existing single-owner install."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import pytest

from stonks.core.protocols import SurvivalReport
from stonks.registry.store import StrategyRegistry
from stonks.store import state as state_mod
from stonks.store.state import SqliteState

#: Version of ``010_accounts.sql``.
ACCOUNTS_VERSION = 10


def legacy_migrations_dir(dest: Path) -> Path:
    """A copy of the migrations older than the accounts one."""
    dest.mkdir(parents=True, exist_ok=True)
    for path in state_mod.MIGRATIONS_DIR.glob("*.sql"):
        if int(path.stem.split("_", 1)[0]) < ACCOUNTS_VERSION:
            shutil.copy(path, dest / path.name)
    return dest


def legacy_state(path: Path, monkeypatch: pytest.MonkeyPatch) -> SqliteState:
    """A state DB migrated only up to 009 (the patch is undone right away)."""
    real = state_mod.MIGRATIONS_DIR
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", legacy_migrations_dir(path.parent / "_mig"))
    state = SqliteState(path)
    state.migrate()
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", real)
    assert ACCOUNTS_VERSION not in state.applied_migrations()
    return state


def register_legacy(
    state: SqliteState,
    artifacts_dir: Path,
    strategy: Any,
    reports: Sequence[SurvivalReport],
    strategy_id: str | None = None,
) -> str:
    """Register into a legacy state DB as its release did. Today's registry
    writes to a scratch DB of today's schema, then the rows are copied with
    only the columns the legacy tables have."""
    with SqliteState(artifacts_dir.parent / "_register.sqlite") as scratch:
        scratch.migrate()
        sid = StrategyRegistry(state=scratch, artifacts_dir=artifacts_dir).register(
            strategy, reports=reports, strategy_id=strategy_id
        )
        for table, key in (("strategies", "id"), ("survival_reports", "strategy_id")):
            columns = [r[1] for r in state.con.execute(f"PRAGMA table_info({table})")]
            names = ", ".join(columns)
            marks = ", ".join("?" for _ in columns)
            for row in scratch.sql(f"SELECT {names} FROM {table} WHERE {key} = ?", [sid]):
                state.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(row))
    return sid


def migrate_to_current(state: SqliteState) -> None:
    state.migrate()
    assert ACCOUNTS_VERSION in state.applied_migrations()
