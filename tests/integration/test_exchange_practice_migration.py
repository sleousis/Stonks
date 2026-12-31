"""The practice stage migration (REQ-LEAD-COIN-18): it rebuilds three
tables, so every stored stage, stage change and gate day has to come
through, and the rules of those tables have to hold afterwards."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from stonks.store import state as state_mod
from stonks.store.state import SqliteState

PF = "pf_default"
AT = "2026-12-01T00:00:00+00:00"
[MIGRATION] = [
    p for p in state_mod.MIGRATIONS_DIR.glob("*.sql") if p.stem.endswith("_exchange_practice_stage")
]
VERSION = int(MIGRATION.stem.split("_", 1)[0])


def _change(state: SqliteState, old: str, new: str) -> None:
    state.execute(
        "INSERT INTO live_stage_changes (portfolio_id, from_stage, to_stage, direction, actor,"
        " reason, gate_report_json, created_at) VALUES (?, ?, ?, 'promote', 'u', 'soak', '{}', ?)",
        [PF, old, new, AT],
    )
    state.execute("UPDATE portfolios SET live_stage = ? WHERE id = ?", [new, PF])


def test_stored_stages_changes_and_gate_days_come_through(tmp_path, monkeypatch):
    before = tmp_path / "before"
    before.mkdir()
    for p in state_mod.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.stem.split("_", 1)[0]) < VERSION:
            shutil.copy(p, before / p.name)
    with monkeypatch.context() as m:
        m.setattr(state_mod, "MIGRATIONS_DIR", before)
        state = SqliteState(tmp_path / "state.sqlite")
        state.migrate()
    _change(state, "sim_paper", "gateway_readonly")
    _change(state, "gateway_readonly", "broker_paper")
    state.execute(
        "INSERT INTO live_gate_days (portfolio_id, session_date, stage, orders_sent, tca_gap_bps,"
        " drift_items, clean, computed_at) VALUES (?, '2026-12-01', 'broker_paper', 3, 1.5, 0, 1,"
        " 'now')",
        [PF],
    )
    changes = [tuple(r) for r in state.sql("SELECT * FROM live_stage_changes ORDER BY id")]
    [day] = [dict(r) for r in state.sql("SELECT * FROM live_gate_days")]

    state.migrate()

    assert VERSION in state.applied_migrations()
    [pf] = state.sql("SELECT live_stage FROM portfolios WHERE id = ?", [PF])
    assert pf["live_stage"] == "broker_paper"
    assert [tuple(r) for r in state.sql("SELECT * FROM live_stage_changes ORDER BY id")] == changes
    assert [dict(r) for r in state.sql("SELECT * FROM live_gate_days")] == [day]
    assert state.sql("PRAGMA foreign_key_check") == []
    state.close()


def test_practice_is_a_stage_and_every_change_is_still_logged(state):
    with pytest.raises(sqlite3.DatabaseError, match="live_stage_changes"):
        state.execute("UPDATE portfolios SET live_stage = 'exchange_practice' WHERE id = ?", [PF])
    _change(state, "sim_paper", "gateway_readonly")
    _change(state, "gateway_readonly", "exchange_practice")
    for sql in (
        "DELETE FROM live_stage_changes",
        "UPDATE live_stage_changes SET reason = 'other'",
    ):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            state.execute(sql)


def test_order_checks_and_finished_practice_orders_never_change(state):
    _change(state, "sim_paper", "exchange_practice")
    state.execute(
        "INSERT INTO exchange_order_checks (portfolio_id, order_type, ticker, quantity, passed,"
        " detail, checked_at, checked_by) VALUES (?, 'limit', 'BTC-EUR.CC', 0.0001, 0, 'no', ?,"
        " 'u')",
        [PF, AT],
    )
    with pytest.raises(sqlite3.DatabaseError, match="append-only"):
        state.execute("UPDATE exchange_order_checks SET passed = 1")
    state.execute(
        "INSERT INTO practice_books (portfolio_id, stage_change_id, currency, start_cash,"
        " started_at) SELECT ?, MAX(id), 'EUR', 100, ? FROM live_stage_changes",
        [PF, AT],
    )
    state.execute(
        "INSERT INTO practice_orders (client_id, book_id, portfolio_id, ticker, side, order_type,"
        " quantity, maker_rate, placed_at, status, price) SELECT 'c1', MAX(id), ?, 'BTC-EUR.CC',"
        " 'buy', 'market', 0.001, 0.004, ?, 'filled', 50000 FROM practice_books",
        [PF, AT],
    )
    with pytest.raises(sqlite3.DatabaseError, match="never changes"):
        state.execute("UPDATE practice_orders SET price = 1")
    with pytest.raises(sqlite3.DatabaseError, match="never deleted"):
        state.execute("DELETE FROM practice_orders")
