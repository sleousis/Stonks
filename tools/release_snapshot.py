"""Keep a small copy of a release's two stores for the upgrade test (REQ-QUAL-MAINT-8).

``tests/fixtures/releases/<version>/`` holds what that release wrote:

- ``state.sql`` and ``lake.sql``: the schema and rows of both stores, as plain
  SQL, so a review can read them;
- ``release.json``: the last migration of each store and the DuckDB version.

``tests/integration/test_upgrade_from_releases.py`` loads each copy, runs this
tree's migrations on it and checks nothing is lost. ``tools/one_way_check.py``
reads ``release.json`` to know which migrations are new.

The data is the seeded end-to-end install (``tests/e2e/stack.py``: canned
prices, people, portfolios, strategies), cut to ``ROWS`` rows a table, and every
table that install leaves empty gets two made-up rows that fit its schema. No
real data, and password hashes and sealed secrets are replaced.

Run it as part of a release, after the version bump::

    uv run python -m tools.release_snapshot --version 1.2.0
"""

from __future__ import annotations

import argparse
import json
import re
import sqlite3
import tempfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

RELEASES = Path("tests/fixtures/releases")
ROWS = 40
MARKET_END = date(2026, 12, 4)
AT = "2026-12-04T21:00:00+00:00"
DAY = "2026-12-04"
FILL_ROWS = 2
DEFAULT_PORTFOLIO = "pf_default"
#: Columns whose value would look like a credential.
SECRET_COLUMNS = {"password_hash", "totp_secret_enc"}
SECRET_VALUE = "replaced-in-the-fixture"
#: Values for rules that span several columns, which the schema walk cannot guess.
SPECIAL: dict[str, dict[str, Any]] = {
    "live_stage_changes": {"from_stage": "sim_paper", "to_stage": "broker_paper"},
    "price_alert_rules": {"target_kind": "ticker", "ticker": "AAA.US", "level": 12.5},
    # a missing return carries its reason, never both and never neither
    "live_record_days": {
        "live_missing": "no snapshot",
        "model_missing": "no model book",
        "replay_missing": "no replay",
    },
    # a record starts after the day it is declared, and seq 0 is the declaration
    "records": {"start_date": "2026-12-07"},
    "record_private": {"kind": "session", "session": "2026-12-07"},
    "record_public": {"kind": "session", "session": "2026-12-07"},
    # a trigger writes each system's first version with the system
    "ranking_versions": {"version": 2},
}
_IN_LIST = r"\b{column}\"?\s+IN\s*\(([^)]*)\)"


def sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return str(int(value))
    if isinstance(value, int | float):
        return repr(value)
    if isinstance(value, bytes):
        return f"X'{value.hex()}'"
    return "'" + str(value).replace("'", "''") + "'"


# ---- the state database -----------------------------------------------------


def _state_tables(con: sqlite3.Connection) -> dict[str, str]:
    """Stored tables and their SQL, without virtual tables and their parts."""
    rows = con.execute(
        "SELECT name, sql FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    virtual = [n for n, sql in rows if sql.upper().startswith("CREATE VIRTUAL")]
    return {
        n: sql
        for n, sql in rows
        if n not in virtual and not any(n.startswith(f"{v}_") for v in virtual)
    }


def _text_value(column: str, row: int) -> str:
    if column == "portfolio_id":
        return DEFAULT_PORTFOLIO
    if column == "ticker":
        return "AAA.US"
    if column.endswith("currency"):
        return "USD"
    if column.endswith("_json") or column == "params":
        return "{}"
    if column.endswith(("_at", "_time", "_until")) or column in {"at", "timestamp"}:
        return AT
    if column.endswith(("_on", "_date", "_day")) or column in {"date", "day", "as_of"}:
        return DAY
    return f"{column}-{row}"


def _state_value(
    con: sqlite3.Connection,
    sql: str,
    column: str,
    kind: str,
    parent: tuple[str, str] | None,
    row: int,
) -> Any:
    if parent:
        table, key = parent
        found = (
            con.execute(
                f'SELECT "{key}" FROM "{table}" ORDER BY rowid LIMIT 1 OFFSET ?', [row - 1]
            ).fetchone()
            or con.execute(f'SELECT "{key}" FROM "{table}" LIMIT 1').fetchone()
        )
        return found[0] if found else None
    if allowed := _allowed(sql, column, row):
        return allowed
    kind = kind.upper()
    if "INT" in kind or "BOOL" in kind:
        return row
    if any(k in kind for k in ("REAL", "NUM", "DOUB", "FLOA", "DEC")):
        return float(row)
    if "BLOB" in kind:
        return f"blob-{row}".encode()
    return _text_value(column, row)


def fill_empty_state_tables(con: sqlite3.Connection) -> list[str]:
    """Two rows for every empty table, parents first. Returns the tables a
    trigger or a check kept empty."""
    tables = _state_tables(con)
    parents = {
        t: {
            r[3]: (r[2], r[4] or "id")
            for r in con.execute(f'PRAGMA foreign_key_list("{t}")').fetchall()
        }
        for t in tables
    }
    empty = [t for t in tables if not con.execute(f'SELECT 1 FROM "{t}" LIMIT 1').fetchone()]
    for _ in range(len(empty)):  # each pass fills tables whose parents now have rows
        left = []
        for table in empty:
            info = con.execute(f'PRAGMA table_info("{table}")').fetchall()
            done = 0
            for row in range(1, FILL_ROWS + 1):
                # A nullable column may break a rule that spans columns, so the
                # second try fills only what the table insists on.
                for needed_only in (False, True):
                    special = SPECIAL.get(table, {})
                    columns = [
                        c
                        for c in info
                        if not needed_only or (c[3] and c[4] is None) or c[5] or c[1] in special
                    ]
                    names = ", ".join(f'"{c[1]}"' for c in columns)
                    values = [
                        special.get(c[1])
                        or _state_value(
                            con, tables[table], c[1], c[2], parents[table].get(c[1]), row
                        )
                        for c in columns
                    ]
                    marks = ", ".join("?" * len(values))
                    try:
                        con.execute(f'INSERT INTO "{table}" ({names}) VALUES ({marks})', values)
                    except (sqlite3.IntegrityError, sqlite3.OperationalError):
                        continue
                    done += 1
                    break
            if not done:
                left.append(table)
        if len(left) == len(empty):
            break
        empty = left
    return sorted(empty)


def dump_state(path: Path, rows: int = ROWS) -> tuple[str, list[str]]:
    """The state database as SQL: tables, rows, then indexes and triggers.
    Also the tables that stayed empty."""
    con = sqlite3.connect(path, isolation_level=None)
    try:
        con.execute("PRAGMA foreign_keys=ON")
        empty = fill_empty_state_tables(con)
        lines = ["PRAGMA foreign_keys=OFF;", "BEGIN;"]
        tables = _state_tables(con)
        for sql in tables.values():
            lines.append(f"{sql};")
        for table in tables:
            cursor = con.execute(f'SELECT * FROM "{table}"')
            names = [d[0] for d in cursor.description]
            kept = cursor.fetchall()
            for record in kept if table == "schema_migrations" else kept[:rows]:
                values = [
                    SECRET_VALUE if name in SECRET_COLUMNS and value is not None else value
                    for name, value in zip(names, record, strict=True)
                ]
                lines.append(
                    f'INSERT INTO "{table}" VALUES ({", ".join(map(sql_literal, values))});'
                )
        if con.execute("SELECT 1 FROM sqlite_master WHERE name = 'sqlite_sequence'").fetchone():
            lines.append("DELETE FROM sqlite_sequence;")
            for name, seq in con.execute("SELECT name, seq FROM sqlite_sequence ORDER BY name"):
                lines.append(f"INSERT INTO sqlite_sequence VALUES ({sql_literal(name)}, {seq});")
        for (sql,) in con.execute(
            "SELECT sql FROM sqlite_master WHERE sql IS NOT NULL"
            " AND (type IN ('index', 'view', 'trigger')"
            " OR (type = 'table' AND sql LIKE 'CREATE VIRTUAL%')) ORDER BY type = 'trigger', name"
        ):
            lines.append(f"{sql};")
        lines.append("COMMIT;")
        return "\n".join(lines) + "\n", empty
    finally:
        con.close()


# ---- the lake ---------------------------------------------------------------


def _allowed(sql: str, column: str, row: int) -> str | None:
    """A value from the column's ``CHECK (column IN (...))``, if it has one."""
    found = re.search(_IN_LIST.format(column=re.escape(column)), sql)
    if not found:
        return None
    values = [v.strip().strip("'") for v in found.group(1).split(",")]
    return values[(row - 1) % len(values)]


def _lake_value(sql: str, column: str, kind: str, row: int) -> str | None:
    if allowed := _allowed(sql, column, row):
        return allowed
    if column == "end_date":
        return None  # a span that is still open; an end must come after its start
    if kind == "TIME":
        return "09:30:00"
    if kind.endswith("[]"):
        return "[]"
    if kind.startswith("DATE"):
        return DAY
    if kind.startswith("TIMESTAMP"):
        return "2026-12-04 21:00:00"
    if kind == "BOOLEAN":
        return "true"
    if any(k in kind for k in ("INT", "DOUBLE", "FLOAT", "DECIMAL", "REAL")):
        return str(row)
    if column.endswith("_json") or kind == "JSON":
        return "{}"
    return f"{column}-{row}"


def _lake_statements(con: Any, rows: int) -> Iterator[str]:
    import duckdb

    tables = con.execute(
        "SELECT table_name, sql FROM duckdb_tables() WHERE NOT internal AND schema_name = 'main'"
        " ORDER BY table_oid"
    ).fetchall()
    for (sql,) in con.execute("SELECT sql FROM duckdb_sequences() WHERE NOT temporary").fetchall():
        yield sql.rstrip(";") + ";"
    for _, sql in tables:
        yield sql.rstrip(";") + ";"
    for table, table_sql in tables:
        info = con.execute(
            "SELECT column_name, data_type FROM duckdb_columns() WHERE table_name = ?"
            " AND schema_name = 'main' ORDER BY column_index",
            [table],
        ).fetchall()
        limit = "" if table == "schema_migrations" else f" LIMIT {rows}"
        picked = ", ".join(f'"{c}"::VARCHAR' for c, _ in info)
        found = con.execute(f'SELECT {picked} FROM "{table}"{limit}').fetchall()
        if not found:
            for row in range(1, FILL_ROWS + 1):
                values = tuple(_lake_value(table_sql, c, kind, row) for c, kind in info)
                marks = ", ".join(map(sql_literal, values))
                try:
                    con.execute(f'INSERT INTO "{table}" VALUES ({marks})')
                except duckdb.Error:
                    continue
                found.append(values)
        for record in found:
            yield f'INSERT INTO "{table}" VALUES ({", ".join(map(sql_literal, record))});'
    for (sql,) in con.execute("SELECT sql FROM duckdb_indexes()").fetchall():
        if sql:
            yield sql.rstrip(";") + ";"
    for (sql,) in con.execute(
        "SELECT sql FROM duckdb_views() WHERE NOT internal AND schema_name = 'main'"
    ).fetchall():
        yield sql.rstrip(";") + ";"


def dump_lake(path: Path, rows: int = ROWS) -> str:
    import duckdb

    con = duckdb.connect(str(path))
    try:
        return "\n".join(_lake_statements(con, rows)) + "\n"
    finally:
        con.close()


# ---- the snapshot -----------------------------------------------------------


def build(out: Path, version: str) -> list[str]:
    """Write the snapshot of the code on the import path into ``out``."""
    import duckdb

    from tests.e2e.stack import build_stack

    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stonks-release-", ignore_cleanup_errors=True) as tmp:
        stack = build_stack(Path(tmp), market_end=MARKET_END)
        state, empty = dump_state(stack.data_dir / "state.sqlite")
        lake = dump_lake(stack.data_dir / "lake.duckdb")
    # The install's own folder has no place in a fixture.
    for text in (str(Path(tmp).resolve()), Path(tmp).resolve().as_posix()):
        state, lake = state.replace(text, "/stonks"), lake.replace(text, "/stonks")
    (out / "state.sql").write_text(state, encoding="utf-8", newline="\n")
    (out / "lake.sql").write_text(lake, encoding="utf-8", newline="\n")
    numbers = {}
    for key, folder in (("state", "migrations_sqlite"), ("lake", "migrations_duckdb")):
        import stonks.store as store

        files = (Path(store.__file__).parent / folder).glob("*.sql")
        numbers[key] = max(int(p.stem.split("_", 1)[0]) for p in files)
    (out / "release.json").write_text(
        json.dumps({"version": version, **numbers, "duckdb": duckdb.__version__}, indent=2) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return empty


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--version", required=True, help="the release, such as 1.2.0")
    parser.add_argument("--out", type=Path, help="default: tests/fixtures/releases/<version>")
    args = parser.parse_args(argv)
    out = args.out or RELEASES / args.version
    empty = build(out, args.version)
    print(f"wrote {out}")
    if empty:
        print(f"tables left empty: {', '.join(empty)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
