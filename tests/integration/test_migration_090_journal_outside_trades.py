"""Migration 090 (REQ-BOOKS-JRN-23, JRN-24): trade reviews no longer need a
fill. ``trade_annotations`` is rebuilt without its foreign key to fills,
keeps its rows and labels, learns the ticker and entry time of each
reviewed trade, and still refuses a review in another portfolio."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.store import state as state_module
from stonks.store.state import SqliteState

TS = "2026-03-02T15:00:00+00:00"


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


def _fill(state: SqliteState, cid: str) -> int:
    state.execute(
        "INSERT INTO orders (client_id, ticker, side, quantity, order_type, status, created_at,"
        " updated_at, portfolio_id, origin) VALUES (?, 'UP.US', 'buy', 1, 'market', 'filled',"
        " ?, ?, 'pf_default', 'manual')",
        [cid, TS, TS],
    )
    cur = state.execute(
        "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
        " portfolio_id) VALUES (?, 'UP.US', 1, 100, 0, ?, 'pf_default')",
        [cid, TS],
    )
    return int(cur.lastrowid or 0)


def test_reviews_and_labels_survive_and_learn_their_trade(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    try:
        _migrate_to(state, 89)
        fill_id = _fill(state, "m1")
        state.execute(
            "INSERT INTO trade_annotations (portfolio_id, trade_id, review, updated_by,"
            " updated_at) VALUES ('pf_default', ?, 'good', 'user:u', 'x')",
            [fill_id],
        )
        state.execute(
            "INSERT INTO trade_labels (portfolio_id, trade_id, kind, label)"
            " VALUES ('pf_default', ?, 'tag', 'breakout')",
            [fill_id],
        )
        state.migrate()
        [row] = state.sql("SELECT * FROM trade_annotations")
        assert (row["trade_id"], row["review"], row["ticker"], row["entry_at"]) == (
            fill_id,
            "good",
            "UP.US",
            TS,
        )
        assert row["exit_at"] is None
        assert [r["label"] for r in state.sql("SELECT label FROM trade_labels")] == ["breakout"]
        fks = state.sql("PRAGMA foreign_key_list(trade_annotations)")
        assert "fills" not in {r["table"] for r in fks}
        assert state.sql("PRAGMA foreign_key_check") == []
        # labels still go with their review
        state.execute("DELETE FROM trade_annotations")
        assert state.sql("SELECT * FROM trade_labels") == []
    finally:
        state.close()


def test_a_review_stays_in_its_trades_portfolio(tmp_path):
    state = SqliteState(tmp_path / "state.sqlite")
    try:
        state.migrate()
        fill_id = _fill(state, "m1")
        state.execute(
            "INSERT INTO users (id, email, display_name, role, created_at)"
            " VALUES ('usr_a', 'a@example.com', 'A', 'trader', 'x')"
        )
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at) VALUES"
            " ('pf_other', 'usr_a', 'Other', 'simulated', 'x')"
        )
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, status, created_at,"
            " updated_at) VALUES ('con_1', 'usr_a', 'csv', 'active', 'x', 'x')"
        )
        cur = state.execute(
            "INSERT INTO broker_activities (connection_id, portfolio_id, external_account_id,"
            " provider_activity_id, kind, ticker, quantity, price, trade_date, synced_at)"
            " VALUES ('con_1', 'pf_other', 'csv', 'r1', 'trade', 'UP.US', 1, 100,"
            " '2026-03-02', 'x')"
        )
        activity_trade = 1_000_000_000_000 + int(cur.lastrowid or 0)
        insert = (
            "INSERT INTO trade_annotations (portfolio_id, trade_id, updated_by, updated_at)"
            " VALUES (?, ?, 'user:u', 'x')"
        )
        state.execute(insert, ["pf_default", fill_id])
        state.execute(insert, ["pf_other", activity_trade])
        with pytest.raises(sqlite3.IntegrityError):
            state.execute(insert, ["pf_other", fill_id])
        with pytest.raises(sqlite3.IntegrityError):
            state.execute(insert, ["pf_default", activity_trade])
        with pytest.raises(sqlite3.IntegrityError):
            state.execute(insert, ["pf_default", 1_000_000_000_999])
    finally:
        state.close()
