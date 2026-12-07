"""Migration 065 (agentic chat): fresh init and an upgrade with old rows."""

from __future__ import annotations

import shutil
import sqlite3

import pytest

from stonks.store import state as state_module
from stonks.store.state import SqliteState

NOW = "2026-12-01T10:00:00+00:00"


def test_fresh_init_has_the_chat_tables(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    tables = {r[0] for r in s.sql("SELECT name FROM sqlite_master WHERE type IN ('table')")}
    for name in (
        "assistant_events",
        "assistant_queue",
        "assistant_interrupts",
        "assistant_skills",
        "assistant_skill_versions",
        "assistant_attachments",
        "assistant_summaries",
        "assistant_prefs",
        "assistant_tool_audit",
        "assistant_cases",
        "assistant_purges",
        "assistant_admin_acceptances",
        "assistant_model_stats",
        "assistant_tool_results",
        "assistant_messages_fts",
    ):
        assert name in tables, name
    s.close()


@pytest.fixture
def upgraded(tmp_path, monkeypatch):
    original = state_module.MIGRATIONS_DIR
    old = tmp_path / "old_migrations"
    old.mkdir()
    for path in state_module.MIGRATIONS_DIR.glob("*.sql"):
        if int(path.stem.split("_", 1)[0]) < 65:
            shutil.copy(path, old / path.name)
    monkeypatch.setattr(state_module, "MIGRATIONS_DIR", old)
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    s.execute(
        "INSERT INTO users (id, email, display_name, role, created_at)"
        " VALUES ('usr_a', 'a@x.test', 'A', 'trader', ?)",
        [NOW],
    )
    s.execute(
        "INSERT INTO assistant_conversations (id, owner_id, title, created_at, updated_at)"
        " VALUES ('cnv_1', 'usr_a', 'Old chat', ?, ?)",
        [NOW, NOW],
    )
    for role, content in (("user", "hello there"), ("assistant", "hi"), ("user", "again")):
        s.execute(
            "INSERT INTO assistant_messages (conversation_id, role, content, created_at)"
            " VALUES ('cnv_1', ?, ?, ?)",
            [role, content, NOW],
        )
    s.execute(
        "INSERT INTO assistant_turns (id, conversation_id, owner_id, model, prompt_version,"
        " status, started_at) VALUES ('trn_a', 'cnv_1', 'usr_a', 'm', 'v', 'running', ?),"
        " ('trn_b', 'cnv_1', 'usr_a', 'm', 'v', 'running', ?)",
        [NOW, NOW],
    )
    s.execute(
        "INSERT INTO order_drafts (id, owner_id, portfolio_id, source, retry_key, ticker, side,"
        " quantity, order_type, reason, reference_price, notional, created_at, expires_at)"
        " VALUES ('od_1', 'usr_a', 'pf_default', 'assistant', 'k1', 'AAPL.US', 'buy', 1,"
        " 'market', 'r', 10, 10, ?, ?)",
        [NOW, NOW],
    )
    monkeypatch.setattr(state_module, "MIGRATIONS_DIR", original)
    s.migrate()
    yield s
    s.close()


def test_upgrade_makes_old_chats_one_linear_branch(upgraded):
    rows = upgraded.sql(
        "SELECT id, parent_id, status FROM assistant_messages WHERE conversation_id = 'cnv_1'"
        " ORDER BY id"
    )
    ids = [r["id"] for r in rows]
    assert [r["parent_id"] for r in rows] == [None, ids[0], ids[1]]
    assert {r["status"] for r in rows} == {"complete"}
    conv = upgraded.sql("SELECT active_leaf_id, last_seq FROM assistant_conversations")[0]
    assert conv["active_leaf_id"] == ids[-1] and conv["last_seq"] == 0


def test_upgrade_interrupts_running_turns_and_keeps_one_running_per_person(upgraded):
    statuses = {
        r["id"]: r["status"] for r in upgraded.sql("SELECT id, status FROM assistant_turns")
    }
    assert statuses == {"trn_a": "interrupted", "trn_b": "interrupted"}
    upgraded.execute("UPDATE assistant_turns SET status = 'running' WHERE id = 'trn_a'")
    with pytest.raises(sqlite3.IntegrityError):
        upgraded.execute("UPDATE assistant_turns SET status = 'running' WHERE id = 'trn_b'")


def test_upgrade_keeps_order_drafts_and_allows_the_new_states(upgraded):
    row = upgraded.sql("SELECT status, ticker FROM order_drafts WHERE id = 'od_1'")[0]
    assert (row["status"], row["ticker"]) == ("pending", "AAPL.US")
    for status in ("withdrawn", "voided", "needs_recheck"):
        upgraded.execute("UPDATE order_drafts SET status = ? WHERE id = 'od_1'", [status])


def test_search_index_covers_old_and_new_messages(upgraded):
    hits = upgraded.sql(
        "SELECT rowid FROM assistant_messages_fts WHERE assistant_messages_fts MATCH 'hello'"
    )
    assert len(hits) == 1
    upgraded.execute(
        "INSERT INTO assistant_messages (conversation_id, role, content, created_at)"
        " VALUES ('cnv_1', 'system', 'hello system note', ?)",
        [NOW],
    )
    hits = upgraded.sql(
        "SELECT rowid FROM assistant_messages_fts WHERE assistant_messages_fts MATCH 'hello'"
    )
    assert len(hits) == 2


def test_chat_priv_6_tool_audit_is_append_only(upgraded):
    upgraded.execute(
        "INSERT INTO assistant_tool_audit (user_id, tool, arguments_sha256, status, duration_ms,"
        " created_at) VALUES ('usr_a', 'get_portfolio', 'abc', 'done', 5, ?)",
        [NOW],
    )
    with pytest.raises(sqlite3.DatabaseError):
        upgraded.execute("UPDATE assistant_tool_audit SET status = 'x'")
    with pytest.raises(sqlite3.DatabaseError):
        upgraded.execute("DELETE FROM assistant_tool_audit")
