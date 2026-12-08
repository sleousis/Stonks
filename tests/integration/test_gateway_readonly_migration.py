"""Migration 074 (first shipped as a second 072, which a fresh store skipped): the read-only gateway stage (REQ-EXEC-STAGE-14) and
execution history that is never deleted (REQ-EXEC-ORD-11)."""

from __future__ import annotations

import shutil
import sqlite3
from pathlib import Path

import pytest

from stonks.store import state as state_mod
from stonks.store.state import SqliteState

VERSION = 74
PF = "pf_default"


def _state_before(path: Path, monkeypatch: pytest.MonkeyPatch) -> SqliteState:
    dest = path.parent / "_mig"
    dest.mkdir()
    for p in state_mod.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.stem.split("_", 1)[0]) < VERSION:
            shutil.copy(p, dest / p.name)
    real = state_mod.MIGRATIONS_DIR
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", dest)
    state = SqliteState(path)
    state.migrate()
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", real)
    return state


def test_existing_stages_history_and_gate_days_survive(tmp_path, monkeypatch):
    state = _state_before(tmp_path / "state.sqlite", monkeypatch)
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, 'sim_paper', 'broker_paper',"
        " 'promote', 'u', 'soak', '{}', '2026-12-01T00:00:00+00:00')",
        [PF],
    )
    state.execute("UPDATE portfolios SET live_stage = 'broker_paper' WHERE id = ?", [PF])
    state.execute(
        "INSERT INTO live_gate_days (portfolio_id, session_date, stage, orders_sent, clean,"
        " computed_at) VALUES (?, '2026-12-01', 'broker_paper', 3, 1, 'now')",
        [PF],
    )
    state.migrate()
    assert VERSION in state.applied_migrations()
    assert state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [PF])[0][0] == (
        "broker_paper"
    )
    [change] = state.sql("SELECT from_stage, to_stage, reason FROM live_stage_changes")
    assert tuple(change) == ("sim_paper", "broker_paper", "soak")
    [day] = state.sql("SELECT stage, orders_sent FROM live_gate_days")
    assert tuple(day) == ("broker_paper", 3)
    state.close()


def test_the_new_stage_is_accepted_and_still_audited(state):
    with pytest.raises(sqlite3.DatabaseError, match="live_stage_changes"):
        state.execute("UPDATE portfolios SET live_stage = 'gateway_readonly' WHERE id = ?", [PF])
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, 'sim_paper', 'gateway_readonly',"
        " 'promote', 'u', 'r', '{}', 'now')",
        [PF],
    )
    state.execute("UPDATE portfolios SET live_stage = 'gateway_readonly' WHERE id = ?", [PF])
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("DELETE FROM live_stage_changes")
    with pytest.raises(sqlite3.IntegrityError):
        state.execute("UPDATE portfolios SET live_stage = 'nonsense' WHERE id = ?", [PF])


@pytest.mark.parametrize("table", ["orders", "fills", "kill_switch_drills", "reconcile_reports"])
def test_execution_history_tables_refuse_deletes(state, table):
    rows = state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?"
        " AND sql LIKE '%BEFORE DELETE%' AND sql LIKE '%never deleted%'",
        [table],
    )
    assert rows, f"{table} has no never-deleted trigger"


def test_a_drill_row_cannot_be_deleted(state):
    state.execute(
        "INSERT INTO kill_switch_drills (ran_at, ran_by, portfolio_id, broker, passed,"
        " report_json) VALUES ('2026-12-01T00:00:00+00:00', 'cli:t', NULL, 'drill', 1, '{}')"
    )
    with pytest.raises(sqlite3.DatabaseError, match="never deleted"):
        state.execute("DELETE FROM kill_switch_drills")
