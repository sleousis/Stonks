"""Migration 070 (REQ-PORT-RULE-20): the ``day_loss`` halt kind.

``risk_halts`` is rebuilt to widen its kind CHECK, keeping its rows, ids,
AUTOINCREMENT counter, indexes and guards. ``reconcile_reports`` and
``price_checks`` refer to it, so both are rebuilt around it with their rows
and counters."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.production.halts import HALT_KINDS, clear_halt, trip_halt
from stonks.store import state as state_module
from stonks.store.state import SqliteState


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


def _migrate_to(state: SqliteState, last: int) -> None:
    state.con.execute(
        "CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TEXT NOT NULL)"
    )
    for file in sorted(state_module.MIGRATIONS_DIR.glob("*.sql")):
        version = int(file.stem.split("_", 1)[0])
        if version > last:
            break
        state.con.executescript(
            f"BEGIN;\n{file.read_text(encoding='utf-8')}\n;\n"
            f"INSERT INTO schema_migrations VALUES ({version}, 'x');\nCOMMIT;"
        )


def test_day_loss_is_a_halt_kind(state):
    assert "day_loss" in HALT_KINDS
    halt, created = trip_halt(
        state, "day_loss", reason="-3.1% today", actor="system", portfolio_id="pf_default"
    )
    assert created and halt.kind == "day_loss"
    clear_halt(state, halt.id, actor="user:usr_owner", reason="checked the book")


def test_the_guards_survive(state):
    trip_halt(state, "day_loss", reason="loss", actor="system", portfolio_id="pf_default")
    with pytest.raises(sqlite3.IntegrityError):
        state.execute("DELETE FROM risk_halts")
    with pytest.raises(sqlite3.IntegrityError):
        state.execute("UPDATE risk_halts SET reason = 'x'")
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(
            "INSERT INTO risk_halts (kind, scope, portfolio_id, reason, tripped_by, tripped_at)"
            " VALUES ('day_loss', 'portfolio', 'pf_default', 'again', 'system', 'x')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(
            "INSERT INTO price_checks (as_of, checked_at, source, status, halt_id)"
            " VALUES ('2026-12-01', 'x', 's', 'clean', 999)"
        )


def test_rows_ids_counters_and_children_survive_the_rebuild(tmp_path):
    old = SqliteState(tmp_path / "old.sqlite")
    _migrate_to(old, 69)
    kill, _ = trip_halt(
        old, "kill", reason="stop", actor="user:usr_owner", scope="global", halt="all"
    )
    drift, _ = trip_halt(
        old, "broker_drift", reason="one share", actor="system", portfolio_id="pf_default"
    )
    old.execute(
        "INSERT INTO reconcile_reports (id, portfolio_id, kind, as_of, taken_at, status, halt_id)"
        " VALUES ('rec_1', 'pf_default', 'eod', '2026-09-25', 'x', 'drift', ?)",
        [drift.id],
    )
    for i in range(3):
        old.execute(
            "INSERT INTO price_checks (as_of, checked_at, source, status, halt_id)"
            " VALUES ('2026-12-01', 'x', 'second', 'systematic', ?)",
            [kill.id if i == 2 else None],
        )
    old.migrate()
    assert [r["id"] for r in old.sql("SELECT id FROM risk_halts ORDER BY id")] == [
        kill.id,
        drift.id,
    ]
    assert old.sql("SELECT halt_id FROM reconcile_reports")[0][0] == drift.id
    checks = old.sql("SELECT id, halt_id FROM price_checks ORDER BY id")
    assert [(r["id"], r["halt_id"]) for r in checks] == [(1, None), (2, None), (3, kill.id)]
    for table in ("reconcile_reports", "price_checks"):
        fks = old.sql(f"PRAGMA foreign_key_list({table})")
        assert [r["table"] for r in fks] == ["risk_halts"]
    assert "idx_price_checks_as_of" in {
        r["name"] for r in old.sql("PRAGMA index_list(price_checks)")
    }
    new, _ = trip_halt(old, "day_loss", reason="loss", actor="system", portfolio_id="pf_default")
    assert new.id == drift.id + 1
    old.execute(
        "INSERT INTO price_checks (as_of, checked_at, source, status) VALUES ('d', 'x', 's', 'clean')"
    )
    assert old.sql("SELECT MAX(id) FROM price_checks")[0][0] == 4
    assert old.sql("PRAGMA foreign_key_check") == []
    old.close()
