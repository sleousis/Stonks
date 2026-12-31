"""Migration 178: event conditions on price alerts (a table rebuild) and
drop-out alerts on screens. Nothing stored is lost, whatever number the
migration has when it runs."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.store import state as state_mod
from stonks.store.migration_files import migration_files
from stonks.store.state import SqliteState

NOW = "2026-12-01T06:00:00+00:00"
TABLES = ("price_alert_rules", "price_alert_state", "price_alert_events")


def _columns(state: SqliteState, table: str) -> set[str]:
    return {r["name"] for r in state.sql(f"PRAGMA table_info({table})")}


@pytest.fixture
def before(tmp_path, monkeypatch):
    """A state DB with every migration before the rebuild, and its folder."""
    files = migration_files(state_mod.MIGRATIONS_DIR)
    [number] = [n for n, p in files if p.stem.endswith("event_alert_rules")]
    folder = tmp_path / "migrations"
    folder.mkdir()
    for n, path in files:
        if n < number:
            (folder / path.name).write_bytes(path.read_bytes())
    rebuild = next(p for n, p in files if n == number)
    monkeypatch.setattr(state_mod, "MIGRATIONS_DIR", folder)
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()

    def go_on() -> None:
        (folder / rebuild.name).write_bytes(rebuild.read_bytes())
        s.migrate()

    yield s, go_on
    s.close()


def test_the_rebuild_keeps_every_column_row_and_counter(before):
    state, go_on = before
    state.execute(
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, level,"
        " created_at, updated_at, trigger_mode, cooldown_hours, expires_on, rearm_pct,"
        " no_price_runs, no_price_tickers_json)"
        " VALUES ('pal_1', 'usr_owner', 'ticker', 'UP.US', 'crosses_above', 150, ?, ?, 'every',"
        " 12, '2027-01-01', 2.5, 3, '[\"UP.US\"]')",
        [NOW, NOW],
    )
    state.execute(
        "INSERT INTO price_alert_state (rule_id, ticker, last_price, last_observed_at, armed)"
        " VALUES ('pal_1', 'UP.US', 151, '2026-12-01', 0)"
    )
    for eid in (7, 9):
        state.execute(
            "INSERT INTO price_alert_events (id, rule_id, owner_id, ticker, observed_at, price,"
            " detail, created_at) VALUES (?, 'pal_1', 'usr_owner', 'UP.US', ?, 151, 'd', ?)",
            [eid, f"2026-12-0{eid - 6}", NOW],
        )
    state.execute("DELETE FROM price_alert_events WHERE id = 9")
    columns = {t: _columns(state, t) for t in TABLES}
    rows = {t: [dict(r) for r in state.sql(f"SELECT * FROM {t}")] for t in TABLES}

    go_on()

    for table in TABLES:
        assert columns[table] <= _columns(state, table), table
        after = [dict(r) for r in state.sql(f"SELECT * FROM {table}")]
        assert [{k: r[k] for k in columns[table]} for r in after] == rows[table]
    new = state.execute(
        "INSERT INTO price_alert_events (rule_id, owner_id, ticker, observed_at, price, detail,"
        " created_at, event_date) VALUES ('pal_1', 'usr_owner', 'UP.US', '2026-12-09', NULL, 'd',"
        " ?, '2026-12-10')",
        [NOW],
    ).lastrowid
    assert new == 10  # an id is never used twice: links name it
    state.execute("DELETE FROM price_alert_rules WHERE id = 'pal_1'")
    assert state.sql("SELECT 1 FROM price_alert_events") == []


def test_an_event_rule_needs_its_lead_time(before):
    state, go_on = before
    go_on()
    insert = (
        "INSERT INTO price_alert_rules (id, owner_id, target_kind, ticker, condition, days_ahead,"
        " created_at, updated_at) VALUES (?, 'usr_owner', 'ticker', 'UP.US', ?, ?, ?, ?)"
    )
    state.execute(insert, ["pal_1", "earnings_within", 7, NOW, NOW])
    state.execute(insert, ["pal_2", "ex_dividend_within", 1, NOW, NOW])
    for bad in (None, 0, 31):
        with pytest.raises(sqlite3.IntegrityError):
            state.execute(insert, ["pal_3", "earnings_within", bad, NOW, NOW])
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(insert, ["pal_4", "crosses_above", 7, NOW, NOW])
