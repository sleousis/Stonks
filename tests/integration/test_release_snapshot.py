"""The tool that keeps a release's data still works on today's schema
(tools/release_snapshot.py, REQ-QUAL-MAINT-8)."""

from __future__ import annotations

import json
import sqlite3

import duckdb

import stonks.store.state as state_mod
from tools import release_snapshot


def test_a_snapshot_of_this_tree_loads_and_covers_every_table(tmp_path):
    empty = release_snapshot.build(tmp_path, "9.9.9")
    assert empty == [], "add a SPECIAL entry for these tables"

    meta = json.loads((tmp_path / "release.json").read_text(encoding="utf-8"))
    assert meta["version"] == "9.9.9"
    assert meta["state"] == len(list(state_mod.MIGRATIONS_DIR.glob("*.sql")))

    text = (tmp_path / "state.sql").read_text(encoding="utf-8")
    assert "$argon2" not in text
    state = sqlite3.connect(":memory:", isolation_level=None)
    state.executescript(text)
    assert state.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert state.execute("SELECT COUNT(*) FROM users").fetchone()[0] >= 2
    state.close()

    lake = duckdb.connect()
    lake.execute((tmp_path / "lake.sql").read_text(encoding="utf-8"))
    assert lake.execute("SELECT COUNT(*) FROM bars").fetchall() == [(release_snapshot.ROWS,)]
    lake.close()
