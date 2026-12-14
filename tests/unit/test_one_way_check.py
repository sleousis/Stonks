"""One-way upgrades are named in the changelog (tools/one_way_check.py, REQ-OPS-CI-14)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import one_way_check as gate

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    release = tmp_path / "tests" / "fixtures" / "releases" / "1.0.0"
    release.mkdir(parents=True)
    (release / "release.json").write_text(
        json.dumps({"version": "1.0.0", "state": 2, "lake": 1, "duckdb": "2.0.1"}),
        encoding="utf-8",
    )
    for folder in gate.STORES.values():
        (tmp_path / "src" / "stonks" / "store" / folder).mkdir(parents=True)
    _lock(tmp_path, "2.1.0")
    _changelog(tmp_path, "## [Unreleased]\n\n### Fixed\n\n- x\n")
    return tmp_path


def _lock(repo: Path, duckdb: str) -> None:
    (repo / "uv.lock").write_text(
        f'[[package]]\nname = "duckdb"\nversion = "{duckdb}"\n', encoding="utf-8"
    )


def _changelog(repo: Path, body: str) -> None:
    (repo / "CHANGELOG.md").write_text(f"# Changelog\n\n{body}", encoding="utf-8")


def _migration(repo: Path, name: str, sql: str, folder: str = "migrations_sqlite") -> None:
    (repo / "src" / "stonks" / "store" / folder / name).write_text(sql, encoding="utf-8")


ONE_WAY = "-- one-way: every token gets an end date.\nUPDATE t SET a = 1;\n"


@pytest.mark.parametrize(
    "sql",
    [
        "DROP TABLE old;",
        "ALTER TABLE t DROP COLUMN a;",
        "ALTER TABLE t RENAME COLUMN a TO b;",
        "ALTER TABLE t ALTER COLUMN a SET DATA TYPE DOUBLE;",
        "DELETE FROM t WHERE a = 1;",
        "ALTER TABLE t ADD COLUMN b TEXT;\nUPDATE t SET b = a;",
        "CREATE TEMP TABLE k AS SELECT * FROM t;\nDROP TABLE t;\nCREATE TABLE t (a TEXT);",
    ],
)
def test_dropping_or_rewriting_stored_data_is_seen(sql):
    assert gate.looks_destructive(sql)


@pytest.mark.parametrize(
    "sql",
    [
        "ALTER TABLE t ADD COLUMN b TEXT;",
        "CREATE TABLE n (updated_at TEXT);",
        "-- DROP TABLE t;\nCREATE INDEX i ON t(a);",
        "CREATE TEMP TABLE k AS SELECT 1;\nDROP TABLE k;",
        "DELETE FROM sqlite_sequence WHERE name = 't';",
        "CREATE TRIGGER g AFTER UPDATE ON t\nBEGIN\n  UPDATE t SET a = 1;\nEND;",
    ],
)
def test_adding_is_not_destructive(sql):
    assert not gate.looks_destructive(sql)


def test_a_one_way_migration_must_be_named_under_the_heading(repo):
    _migration(repo, "003_tokens.sql", ONE_WAY)
    errors, _ = gate.check(repo)
    assert len(errors) == 1
    assert "state migration 003" in errors[0]
    _changelog(repo, "## [Unreleased]\n\n### Fixed\n\n- state migration 003 changed tokens\n")
    assert gate.check(repo)[0]  # named, but not under the heading
    _changelog(
        repo, f"## [Unreleased]\n\n{gate.HEADING}\n\n- state migration 003: tokens.\n\n### Fixed\n"
    )
    assert gate.check(repo) == ([], [])


def test_the_heading_of_an_older_release_does_not_count(repo):
    _migration(repo, "003_tokens.sql", ONE_WAY)
    _changelog(
        repo,
        f"## [Unreleased]\n\n- x\n\n## [1.0.0] - 2026-12-05\n\n{gate.HEADING}\n\n"
        "- state migration 003\n",
    )
    assert gate.check(repo)[0]


def test_migrations_the_last_release_shipped_do_not_count(repo):
    _migration(repo, "002_old.sql", ONE_WAY)
    assert gate.check(repo) == ([], [])


def test_an_undecided_destructive_migration_warns_then_stops_a_release(repo):
    _migration(repo, "002_bars.sql", "DROP TABLE bars;", "migrations_duckdb")
    errors, warnings = gate.check(repo)
    assert errors == []
    assert "lake migration 002" in warnings[0]
    _changelog(repo, "## [1.1.0] - 2027-01-10\n\n- x\n")
    errors, warnings = gate.check(repo, "1.1.0")
    assert "lake migration 002" in errors[0]
    assert warnings == []
    _migration(
        repo,
        "002_bars.sql",
        "-- two-way: a copy of bars_v2.\nDROP TABLE bars;",
        "migrations_duckdb",
    )
    assert gate.check(repo, "1.1.0") == ([], [])


def test_a_release_without_a_section_fails(repo):
    _migration(repo, "003_add.sql", "ALTER TABLE t ADD COLUMN b TEXT;")
    assert "no [1.1.0] section" in gate.check(repo, "1.1.0")[0][0]
    assert gate.check(repo, "1.1.0-rc.1") == ([], [])  # falls back to [Unreleased]


def test_a_new_major_duckdb_must_be_named(repo):
    _lock(repo, "3.0.0")
    assert "DuckDB 3" in gate.check(repo)[0][0]
    _changelog(
        repo, f"## [Unreleased]\n\n{gate.HEADING}\n\n- Lake files need DuckDB 3 from now on.\n"
    )
    assert gate.check(repo) == ([], [])


def test_the_next_release_of_this_repository_passes():
    errors, _ = gate.check(ROOT)
    assert errors == []


def test_the_release_that_moved_to_duckdb_2_says_so():
    text = gate.section((ROOT / "CHANGELOG.md").read_text(encoding="utf-8"), "1.0.0")
    assert "DuckDB 2" in gate.one_way_part(text or "")
