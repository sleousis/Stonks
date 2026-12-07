"""Two state migrations once shared number 072 (PRs #116 and #121).

They are now 072 gateway_readonly_stage, 073 assistant_chat and
074 assistant_queue_edit_hold. A DB migrated by older code recorded 72 (and
maybe 73) for whichever files ran, so the migrator reconciles those rows
from the schema itself before applying anything. Each history below must
end with every migration applied exactly once and its data kept."""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest

from stonks.store import state as state_mod
from stonks.store.state import SqliteState

GATEWAY = "072_gateway_readonly_stage.sql"
CHAT = "073_assistant_chat.sql"
HOLD = "074_assistant_queue_edit_hold.sql"


def _dir_with(tmp: Path, name: str, extra: dict[str, str]) -> Path:
    """Migrations 001-071 plus ``extra`` (new file name -> name to use)."""
    dest = tmp / name
    dest.mkdir()
    for p in state_mod.MIGRATIONS_DIR.glob("*.sql"):
        if int(p.stem.split("_", 1)[0]) < 72:
            shutil.copy(p, dest / p.name)
    for src, as_name in extra.items():
        shutil.copy(state_mod.MIGRATIONS_DIR / src, dest / as_name)
    return dest


def _old_state(tmp: Path, monkeypatch: pytest.MonkeyPatch, extra: dict[str, str]) -> SqliteState:
    migs = _dir_with(tmp, "_old", extra)
    real = state_mod.MIGRATIONS_DIR
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", migs)
    s = SqliteState(tmp / "state.sqlite")
    s.migrate()
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", real)
    return s


def _columns(s: SqliteState, table: str) -> set[str]:
    return {r[1] for r in s.sql(f"PRAGMA table_info({table})")}


def _assert_all_applied(s: SqliteState) -> None:
    latest = max(int(p.stem.split("_", 1)[0]) for p in state_mod.MIGRATIONS_DIR.glob("*.sql"))
    assert s.applied_migrations() == list(range(1, latest + 1))
    [sql] = s.sql("SELECT sql FROM sqlite_master WHERE type='table' AND name='live_stage_changes'")
    assert "gateway_readonly" in sql[0]
    assert "active_leaf_id" in _columns(s, "assistant_conversations")
    assert "editing_until" in _columns(s, "assistant_queue")


def _add_conversation(s: SqliteState) -> None:
    s.execute(
        "INSERT INTO users (id, display_name, role, created_at)"
        " VALUES ('u1', 'U', 'trader', '2026-12-06T00:00:00+00:00')"
    )
    s.execute(
        "INSERT INTO assistant_conversations (id, owner_id, title, created_at, updated_at)"
        " VALUES ('c1', 'u1', 'kept', '2026-12-06T00:00:00+00:00', '2026-12-06T00:00:00+00:00')"
    )


def test_fresh_db(tmp_path):
    with SqliteState(tmp_path / "state.sqlite") as s:
        s.migrate()
        _assert_all_applied(s)


def test_db_that_ran_072_as_the_gateway_stage(tmp_path, monkeypatch):
    """PR #121 code: 72 is the gateway stage, the chat never ran."""
    s = _old_state(tmp_path, monkeypatch, {GATEWAY: GATEWAY})
    assert s.applied_migrations()[-1] == 72
    s.migrate()
    _assert_all_applied(s)
    s.close()


def test_db_that_ran_072_073_as_the_chat(tmp_path, monkeypatch):
    """PR #116 branch code: 72 is the chat, 73 the edit hold, no gateway."""
    s = _old_state(
        tmp_path,
        monkeypatch,
        {CHAT: "072_assistant_chat.sql", HOLD: "073_assistant_queue_edit_hold.sql"},
    )
    assert s.applied_migrations()[-2:] == [72, 73]
    _add_conversation(s)
    s.migrate()
    _assert_all_applied(s)
    assert s.sql("SELECT title FROM assistant_conversations WHERE id = 'c1'")[0][0] == "kept"
    s.close()


def test_db_that_ran_the_chat_then_failed_on_the_duplicate(tmp_path, monkeypatch):
    """Merged main before this fix: 072_assistant_chat ran, 072_gateway hit the
    UNIQUE error and rolled back, 073 never ran."""
    s = _old_state(tmp_path, monkeypatch, {CHAT: "072_assistant_chat.sql"})
    _add_conversation(s)
    s.migrate()
    _assert_all_applied(s)
    assert s.sql("SELECT title FROM assistant_conversations WHERE id = 'c1'")[0][0] == "kept"
    s.close()


def test_db_that_ran_the_chat_and_hold_but_not_the_gateway_on_merged_main(tmp_path, monkeypatch):
    """Merged main, restarted twice: 72 chat, then 73 hold, gateway skipped."""
    s = _old_state(
        tmp_path,
        monkeypatch,
        {CHAT: "072_assistant_chat.sql", HOLD: "073_assistant_queue_edit_hold.sql"},
    )
    s.migrate()
    s.migrate()
    _assert_all_applied(s)
    s.close()
