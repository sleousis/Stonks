"""Migration 075 (REQ-OPS-CD-29): the ``deploy`` notification category.
The notification tables are rebuilt to widen their category checks; their
rows, ids, indexes, counters and ``claimed_by`` (057) survive."""

from __future__ import annotations

import sqlite3

import pytest

from stonks.store.state import MIGRATIONS_DIR, SqliteState

NOW = "2026-12-06T06:00:00+00:00"
SCRIPT = next(MIGRATIONS_DIR.glob("*_deploy_category.sql"))


@pytest.fixture
def state(tmp_path):
    s = SqliteState(tmp_path / "state.sqlite")
    s.migrate()
    yield s
    s.close()


def _seed(state: SqliteState) -> tuple[int, int, int]:
    alert_id = int(
        state.execute(
            "INSERT INTO alerts (level, title, message, created_at, user_id, category)"
            " VALUES ('info', 't', 'm', ?, 'usr_owner', 'deploy')",
            [NOW],
        ).lastrowid
        or 0
    )
    outbox_id = int(
        state.execute(
            "INSERT INTO notification_outbox (user_id, category, level, urgency, title, body,"
            " dedupe_key, alert_id, created_at)"
            " VALUES ('usr_owner', 'deploy', 'info', 'normal', 't', 'b', 'deploy:d1:done', ?, ?)",
            [alert_id, NOW],
        ).lastrowid
        or 0
    )
    delivery_id = int(
        state.execute(
            "INSERT INTO notification_deliveries (notification_id, user_id, channel, status,"
            " next_attempt_at, created_at, updated_at, claimed_by)"
            " VALUES (?, 'usr_owner', 'telegram', 'sending', ?, ?, ?, 'worker-1')",
            [outbox_id, NOW, NOW, NOW],
        ).lastrowid
        or 0
    )
    state.execute(
        "INSERT INTO notification_prefs (user_id, category, channel, enabled, updated_at)"
        " VALUES ('usr_owner', 'deploy', 'webpush', 0, ?)",
        [NOW],
    )
    return alert_id, outbox_id, delivery_id


def test_every_notification_table_takes_deploy(state):
    """REQ-OPS-CD-29: deploy notices are a category of their own."""
    _seed(state)
    with pytest.raises(sqlite3.IntegrityError):
        state.execute(
            "INSERT INTO notification_prefs (user_id, category, channel, enabled, updated_at)"
            " VALUES ('usr_owner', 'gossip', 'webpush', 0, ?)",
            [NOW],
        )


def test_the_rebuild_keeps_rows_ids_claims_and_counters(state):
    """REQ-OPS-CD-29: the rebuild loses no notification and reuses no id."""
    alert_id, outbox_id, delivery_id = _seed(state)
    state.con.executescript(SCRIPT.read_text(encoding="utf-8"))
    row = state.sql(
        "SELECT d.id, d.claimed_by, o.id AS outbox, o.alert_id FROM notification_deliveries d"
        " JOIN notification_outbox o ON o.id = d.notification_id"
    )[0]
    assert (row["id"], row["claimed_by"], row["outbox"], row["alert_id"]) == (
        delivery_id,
        "worker-1",
        outbox_id,
        alert_id,
    )
    assert state.sql("SELECT enabled FROM notification_prefs")[0]["enabled"] == 0
    fresh = state.execute(
        "INSERT INTO alerts (level, title, message, created_at) VALUES ('info', 'x', 'y', ?)",
        [NOW],
    ).lastrowid
    assert fresh == alert_id + 1
    names = {
        r["name"]
        for r in state.sql(
            "SELECT name FROM sqlite_master WHERE type = 'index' AND sql IS NOT NULL"
        )
    }
    assert {
        "idx_alerts_level",
        "idx_alerts_user",
        "ux_outbox_user_dedupe",
        "idx_outbox_user",
        "idx_deliveries_due",
        "idx_deliveries_user",
        "ux_notification_prefs",
    } <= names
