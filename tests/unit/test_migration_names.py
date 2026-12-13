"""Applied migrations are recorded by name, so the deployer can compare
two releases' schemas and refuse a downgrade (auto-deploy findings 5, 6)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from stonks.store.lake import DuckDBLake
from stonks.store.migration_names import MigrationMismatch
from stonks.store.state import SqliteState


def test_state_records_every_migration_by_name(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as state:
        state.migrate()
        names = state.applied_migration_names()
    assert names[0].startswith("001_")
    assert "081_drain" in names
    assert names == sorted(names)


def test_lake_records_every_migration_by_name(tmp_path):
    with DuckDBLake(tmp_path / "l.duckdb") as lake:
        lake.migrate()
        names = lake.applied_migration_names()
    assert names and names[0].startswith("001_")


def test_an_old_state_file_gets_its_names_filled(tmp_path):
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    con = sqlite3.connect(path)
    con.execute("UPDATE schema_migrations SET name = NULL")
    con.commit()
    con.close()
    with SqliteState(path) as state:
        state.migrate()
        assert "081_drain" in state.applied_migration_names()


def test_a_number_that_names_another_file_is_refused(tmp_path):
    path = tmp_path / "s.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    con = sqlite3.connect(path)
    con.execute("UPDATE schema_migrations SET name = '079_something_else' WHERE version = 79")
    con.commit()
    con.close()
    with SqliteState(path) as state, pytest.raises(MigrationMismatch, match="079"):
        state.migrate()


def _legacy_state(tmp_path, monkeypatch, layout: dict[str, int]):
    """A state file migrated by an older checkout: the files of this release,
    with the numbers ``layout`` gives some of them (a file mapped to 0 is
    left out), and no names recorded, as before names were kept."""
    import shutil

    from stonks.store import state as state_mod

    real = state_mod.MIGRATIONS_DIR
    old = tmp_path / "old_migrations"
    old.mkdir()
    for path in sorted(real.glob("*.sql")):
        number = layout.get(path.stem)
        if number == 0:
            continue
        name = path.name if number is None else f"{number:03d}_{path.stem.split('_', 1)[1]}.sql"
        shutil.copy(path, old / name)
    db = tmp_path / "s.sqlite"
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", old)
    with SqliteState(db) as state:
        state.migrate()
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", real)
    con = sqlite3.connect(db)
    con.execute("UPDATE schema_migrations SET name = NULL")
    con.commit()
    con.close()
    return db


# The dev checkout before main renumbered (PR #144): two 072 files, of
# which only 072_assistant_chat ran, then 073_assistant_queue_edit_hold.
_BEFORE_144: dict[str, int] = {
    "072_gateway_readonly_stage": 0,
    "073_assistant_chat": 72,
    "074_assistant_queue_edit_hold": 73,
    # Every later file is left out, so a new migration needs no edit here.
    **{
        p.stem: 0
        for p in sorted(
            Path(__file__).resolve().parents[2].glob("src/stonks/store/migrations_sqlite/*.sql")
        )
        if int(p.stem.split("_", 1)[0]) > 74
    },
    "075_calendar_feeds_universe_sharing": 0,
    "076_assistant_model_switches": 0,
    "077_lab_trial_trades": 0,
    "078_api_hardening": 0,
    "079_notify_decisions": 0,
    "080_deploy_category": 0,
    "081_drain": 0,
    "082_user_language": 0,
    "083_lab_governance": 0,
    "084_passkeys": 0,
    "085_health_alert_state": 0,
    "086_cyprus_tax_and_journal_days": 0,
    "087_assistant_chat_mode": 0,
    "088_dormant_accounts": 0,
    "089_broker_capability_checks": 0,
    "090_journal_outside_trades": 0,
    "091_order_overrides": 0,
    "092_trade_review_history": 0,
    "093_broker_order_messages": 0,
    "095_pnl_and_tick_records": 0,
}


def test_a_renumbered_migration_is_matched_by_its_schema(tmp_path, monkeypatch):
    """REQ-OPS-CD-20: a database that ran the chat migrations as 072 and 073
    gets them recorded as 073 and 074, and the gateway migration it never
    ran (it shared 072) runs now, instead of being skipped for ever."""
    db = _legacy_state(tmp_path, monkeypatch, _BEFORE_144)
    with SqliteState(db) as state:
        state.migrate()
        names = state.applied_migration_names()
        triggers = {
            row[0]
            for row in state.con.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        }
    for stem in (
        "072_gateway_readonly_stage",
        "073_assistant_chat",
        "074_assistant_queue_edit_hold",
        "081_drain",
    ):
        assert stem in names
    assert "orders_never_deleted" in triggers


def test_a_database_with_main_numbering_is_left_alone(tmp_path, monkeypatch):
    """Rows from before names were kept, numbered like this release: the
    probes agree, so only the names are filled in."""
    db = _legacy_state(tmp_path, monkeypatch, {})
    with SqliteState(db) as state:
        state.migrate()
        names = state.applied_migration_names()
    assert names[71:74] == [
        "072_gateway_readonly_stage",
        "073_assistant_chat",
        "074_assistant_queue_edit_hold",
    ]
