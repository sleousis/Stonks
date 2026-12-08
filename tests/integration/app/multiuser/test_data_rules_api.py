"""Retention and quarantined bars over the API (REQ-QUAL-PRIV-2,
REQ-DATA-QUAL-12, Owner DATA3): only admins run retention or release a
quarantined bar, and a release is audited."""

from __future__ import annotations

from datetime import datetime

from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState


def _quarantine(settings) -> int:
    with DuckDBLake(settings.lake.path) as lake:
        lake.con.execute(
            "INSERT INTO quarantined_bars (ticker, timestamp, interval, open, high, low, close,"
            " adj_close, volume, reasons, source, quarantined_at)"
            " VALUES ('ZZQ.US', ?, '1d', 5, 5, 5, 5, 5, 10, 'spike,gap', 'fake', ?)",
            [datetime(2026, 1, 5), datetime(2026, 1, 6)],
        )
        return int(lake.con.execute("SELECT max(id) FROM quarantined_bars").fetchone()[0])


def test_the_retention_table_and_a_run(client, people):
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    table = client.get("/api/ops/retention", headers=ada)
    assert table.status_code == 200, table.text
    rules = {r["rule"]: r for r in table.json()}
    assert rules["audit_log"]["keep"] == "at least 10 years"
    assert client.post("/api/ops/retention", json={}, headers=alice).status_code == 403
    run = client.post("/api/ops/retention", json={"dry_run": True}, headers=ada)
    assert run.status_code == 200, run.text
    body = run.json()
    assert body["dry_run"] is True
    assert {r["rule"]: r["status"] for r in body["rules"]}["quarantined_bars"] == "done"


def test_only_admins_release_a_quarantined_bar_with_a_reason(client, settings, people):
    ada, alice = people["ada"]["headers"], people["alice"]["headers"]
    bar_id = _quarantine(settings)
    listed = client.get("/api/data/quarantine?ticker=ZZQ.US", headers=alice)
    assert listed.status_code == 200, listed.text
    page = listed.json()
    assert page["total"] == 1
    assert page["items"][0]["reasons"] == ["spike", "gap"]
    url = f"/api/data/quarantine/{bar_id}/release"
    assert client.post(url, json={"reason": "a real crash"}, headers=alice).status_code == 403
    assert client.post(url, json={"reason": ""}, headers=ada).status_code == 422
    done = client.post(url, json={"reason": "a real crash"}, headers=ada)
    assert done.status_code == 200, done.text
    assert done.json()["release_reason"] == "a real crash"
    assert client.post(url, json={"reason": "again"}, headers=ada).status_code == 409
    missing = client.post(
        "/api/data/quarantine/999999/release", json={"reason": "x y z"}, headers=ada
    )
    assert missing.status_code == 404
    with SqliteState(settings.state.path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = 'quarantine.released'")
    assert len(rows) == 1
