"""Every migration runs on the data of each earlier release and loses nothing
(REQ-QUAL-MAINT-8).

``tests/fixtures/releases/<version>`` is a copy of what that release wrote in
both stores, with rows in every table (``tools/release_snapshot.py``). Each is
loaded, migrated with this tree's code and compared row by row."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

import duckdb
import pytest

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.store import lake as lake_mod
from stonks.store import state as state_mod
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tools.release_snapshot import sql_literal

ROOT = Path(__file__).resolve().parents[2]
RELEASES = sorted((ROOT / "tests" / "fixtures" / "releases").iterdir())

#: Stored values a migration changes on purpose, as ``table.column``. Each
#: one-way change is named under "One-way upgrade" in CHANGELOG.md.
CHANGED_ON_PURPOSE = {
    "api_tokens.expires_at",  # state 078: every token ends
    "assistant_turns.status",  # state 073: turns a crash left running are closed
    "model_versions.error",  # state 112: the raw text moves to error_detail, checked below
}
BOOKKEEPING = {"schema_migrations"}
ISO_TIME = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d")
OFFSET = re.compile(r"(?:Z|[+-]\d\d:\d\d)$")


def _rows(records: list[dict[str, Any]], columns: list[str]) -> Counter:
    return Counter(tuple(repr(r[c]) for c in columns) for r in records)


def _lost(
    before: dict[str, list[dict[str, Any]]], after: dict[str, list[dict[str, Any]]]
) -> list[str]:
    """What the upgrade dropped or changed: tables, columns and rows."""
    lost = []
    for table, records in before.items():
        if table not in after:
            lost.append(f"{table}: the table is gone")
            continue
        if not records:
            continue
        kept = after[table][0] if after[table] else {}
        gone = [c for c in records[0] if c not in kept]
        if gone:
            lost.append(f"{table}: no {', '.join(gone)} any more, or no row left")
            continue
        columns = [c for c in records[0] if f"{table}.{c}" not in CHANGED_ON_PURPOSE]
        missing = _rows(records, columns) - _rows(after[table], columns)
        lost += [f"{table}: row changed or gone {row}" for row in missing]
    return lost


def _state_content(con: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    con.row_factory = sqlite3.Row
    names = [
        r[0]
        for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            " AND name NOT LIKE '%_fts%'"
        )
    ]
    return {
        n: [dict(r) for r in con.execute(f'SELECT * FROM "{n}"')]
        for n in names
        if n not in BOOKKEEPING
    }


def _lake_content(con: duckdb.DuckDBPyConnection) -> dict[str, list[dict[str, Any]]]:
    tables = con.execute(
        "SELECT table_name FROM duckdb_tables() WHERE NOT internal AND schema_name = 'main'"
    ).fetchall()
    out = {}
    for (name,) in tables:
        if name in BOOKKEEPING:
            continue
        cursor = con.execute(f'SELECT * FROM "{name}"')
        columns = [d[0] for d in cursor.description or []]
        out[name] = [dict(zip(columns, row, strict=True)) for row in cursor.fetchall()]
    return out


def _latest(folder: Path) -> int:
    return max(int(p.stem.split("_", 1)[0]) for p in folder.glob("*.sql"))


def _old_state(release: Path, path: Path) -> dict[str, list[dict[str, Any]]]:
    con = sqlite3.connect(path, isolation_level=None)
    con.executescript((release / "state.sql").read_text(encoding="utf-8"))
    con.execute(
        "UPDATE api_tokens SET expires_at = NULL WHERE id = (SELECT MAX(id) FROM api_tokens)"
    )
    content = _state_content(con)
    con.close()
    return content


@pytest.fixture(params=RELEASES, ids=lambda p: p.name)
def release(request) -> Path:
    return request.param


def test_the_state_database_keeps_every_row(release, tmp_path):
    path = tmp_path / "state.sqlite"
    before = _old_state(release, path)
    assert [t for t, rows in before.items() if not rows] == []  # no table goes untested
    with SqliteState(path) as state:
        state.migrate()
        assert state.applied_migrations() == list(range(1, _latest(state_mod.MIGRATIONS_DIR) + 1))
        assert [tuple(r) for r in state.sql("PRAGMA integrity_check")] == [("ok",)]
        assert _lost(before, _state_content(state.con)) == []
        # 078: the token without an end date has one now.
        assert state.sql("SELECT 1 FROM api_tokens WHERE expires_at IS NULL") == []
        # 112: the raw error of a failed refit moved, word for word.
        raw = {(r["strategy_id"], r["version"], r["error"]) for r in before["model_versions"]}
        moved = state.sql("SELECT strategy_id, version, error_detail FROM model_versions")
        assert {tuple(r) for r in moved} == raw


def test_the_upgrade_breaks_no_reference(release, tmp_path):
    path = tmp_path / "state.sqlite"
    _old_state(release, path)
    with SqliteState(path) as state:
        before = Counter(r[0] for r in state.sql("PRAGMA foreign_key_check"))
        state.migrate()
        after = Counter(r[0] for r in state.sql("PRAGMA foreign_key_check"))
        assert after - before == Counter()


def test_stored_times_of_the_state_database_carry_their_offset(release, tmp_path):
    """REQ-QUAL-I18N-5: what the release and the migrations wrote is UTC with
    an offset, so no reader has to guess."""
    path = tmp_path / "state.sqlite"
    _old_state(release, path)
    with SqliteState(path) as state:
        state.migrate()
        content = _state_content(state.con)
    bare = {
        f"{table}.{column}"
        for table, rows in content.items()
        for row in rows
        for column, value in row.items()
        if isinstance(value, str) and ISO_TIME.match(value) and not OFFSET.search(value)
    }
    assert bare == set()


def test_the_lake_keeps_every_row(release, tmp_path):
    path = tmp_path / "lake.duckdb"
    con = duckdb.connect(str(path))
    con.execute((release / "lake.sql").read_text(encoding="utf-8"))
    before = _lake_content(con)
    con.close()
    assert [t for t, rows in before.items() if not rows] == []
    lake = DuckDBLake(path)
    try:
        lake.migrate()
        assert lake.applied_migrations() == list(range(1, _latest(lake_mod.MIGRATIONS_DIR) + 1))
        assert _lost(before, _lake_content(lake.con)) == []
    finally:
        lake.close()


def test_the_new_code_reads_the_old_books(release, tmp_path):
    path = tmp_path / "state.sqlite"
    _old_state(release, path)
    with SqliteState(path) as state:
        state.migrate()
        state.migrate()  # a second start changes nothing
        [row] = state.sql("SELECT * FROM portfolios WHERE id = ?", [DEFAULT_PORTFOLIO_ID])
        assert row["live_stage"] == "sim_paper"
        state.execute("UPDATE portfolios SET name = 'renamed' WHERE id = ?", [row["id"]])


def test_every_released_version_has_a_snapshot():
    """The release step that makes one (CONTRIBUTING.md) was not skipped."""
    changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    released = set(re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE))
    stored = {
        json.loads((p / "release.json").read_text(encoding="utf-8"))["version"] for p in RELEASES
    }
    assert released == stored, "run: uv run python -m tools.release_snapshot --version <version>"


def test_a_lost_row_or_column_is_caught():
    before = {"t": [{"id": 1, "v": "a"}, {"id": 2, "v": "b"}]}
    assert (
        _lost(before, {"t": [{"id": 2, "v": "b", "new": 0}, {"id": 1, "v": "a", "new": 0}]}) == []
    )
    assert _lost(before, {"t": [{"id": 1, "v": "a"}]})
    assert _lost(before, {"t": [{"id": 1}, {"id": 2}]})
    assert _lost(before, {})


def test_literals_round_trip():
    values = ["it's", None, 1, 2.5, b"\x00\xff", ""]
    con = sqlite3.connect(":memory:")
    [row] = con.execute(f"SELECT {', '.join(map(sql_literal, values))}")
    con.close()
    assert list(row) == values
