"""Cursor paging helpers: an opaque cursor over a stable keyset order
(REQ-API-LIST-3, REQ-API-LIST-9)."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.app.errors import ValidationError
from stonks.app.pagination import Keyset, and_where, decode_cursor, encode_cursor


def test_a_cursor_round_trips_and_is_url_safe():
    token = encode_cursor(["2026-12-12T10:00:00+00:00", 42])
    assert set(token) <= set("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_")
    assert decode_cursor(token, 2) == ["2026-12-12T10:00:00+00:00", 42]


@pytest.mark.parametrize(
    "token",
    ["not base64 !!", encode_cursor([1]), encode_cursor([True, 1]), encode_cursor([None, 1])],
)
def test_a_foreign_or_wrong_width_cursor_is_a_validation_error(token):
    with pytest.raises(ValidationError):
        decode_cursor(token, 2)


def test_and_where_joins_or_starts_a_clause():
    assert and_where("", "") == ""
    assert and_where("", "x < ?") == " WHERE x < ?"
    assert and_where(" WHERE a = ?", "x < ?") == " WHERE a = ? AND x < ?"
    assert and_where(" WHERE a = ?", "") == " WHERE a = ?"


@pytest.fixture
def db():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE t (at TEXT NOT NULL, id INTEGER PRIMARY KEY)")
    yield con
    con.close()


def _add(con: sqlite3.Connection, rows: list[tuple[str, int]]) -> None:
    con.executemany("INSERT INTO t (at, id) VALUES (?, ?)", rows)


def _page(con: sqlite3.Connection, keys: Keyset, cursor: str | None, limit: int):
    after, params = keys.after(cursor)
    rows = con.execute(
        f"SELECT * FROM t{and_where('', after)} ORDER BY {keys.order_by} LIMIT ?",
        [*params, limit + 1],
    ).fetchall()
    return [r["id"] for r in rows[:limit]], keys.next_cursor(rows, ("at", "id"), limit)


def test_keyset_pages_never_repeat_or_skip_rows_with_equal_keys_while_rows_arrive(db):
    con = db
    # Five rows share one timestamp: only the id tells them apart.
    _add(con, [("2026-12-01", i) for i in range(1, 6)])
    keys = Keyset("at", "id")
    seen, nxt = _page(con, keys, None, 2)
    assert seen == [5, 4] and nxt is not None
    # New rows arrive at the top: an offset page would now repeat 4 and 5.
    _add(con, [("2026-12-02", 6), ("2026-12-02", 7)])
    while nxt is not None:
        ids, nxt = _page(con, keys, nxt, 2)
        seen += ids
    assert seen == [5, 4, 3, 2, 1]


def test_the_last_page_has_no_next_cursor(db):
    _add(db, [("2026-12-01", 1), ("2026-12-01", 2)])
    ids, nxt = _page(db, Keyset("at", "id"), None, 2)
    assert ids == [2, 1] and nxt is None


def test_a_keyset_needs_a_column():
    with pytest.raises(ValueError):
        Keyset()
