"""S7: backups on disk over the API: list, verify and a staged restore
(admin, fresh second factor, typed confirmation)."""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from tests.integration.app.stepup import allow_step_up


@pytest.fixture
def backup_id(app, settings, tmp_path) -> str:
    settings.backup.dir = tmp_path / "backups"
    return app.state.services.backups.run().backup_id


def _wait(client, job_id: str, headers: dict, timeout: float = 60) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        job = client.get(f"/api/jobs/{job_id}", headers=headers).json()
        if job["status"] in ("succeeded", "failed", "cancelled"):
            return job
        time.sleep(0.05)
    raise AssertionError(f"job {job_id} did not finish")


def test_admins_list_backups_on_disk(client, people, backup_id):
    listed = client.get("/api/backups", headers=people["ada"]["headers"])
    assert listed.status_code == 200, listed.text
    [item] = listed.json()["items"]
    assert item["id"] == backup_id and item["created_at"]
    assert item["size_bytes"] > 0
    assert client.get("/api/backups", headers=people["alice"]["headers"]).status_code == 403


def test_verify_reports_problems(client, settings, people, backup_id):
    ada = people["ada"]["headers"]
    ok = client.post(f"/api/backups/{backup_id}/verify", headers=ada)
    assert ok.status_code == 200, ok.text
    assert ok.json() == {"backup_id": backup_id, "ok": True, "problems": []}
    state_copy = Path(settings.backup.dir) / backup_id / "state" / "state.sqlite"
    state_copy.write_bytes(state_copy.read_bytes() + b"tampered")
    bad = client.post(f"/api/backups/{backup_id}/verify", headers=ada).json()
    assert bad["ok"] is False and any("state.sqlite" in p for p in bad["problems"])
    missing = client.post("/api/backups/stonks-20990101T000000Z/verify", headers=ada)
    assert missing.status_code == 404


def _live_rows(settings) -> dict[str, list[dict]]:
    """The rows a restore changes in its copy, as the live file has them."""
    from stonks.store.state import SqliteState

    with SqliteState(settings.state.path) as state:
        return {
            table: [dict(r) for r in state.sql(f"SELECT * FROM {table} ORDER BY rowid")]
            for table in ("users", "sessions", "risk_halts", "portfolios", "subscriptions")
        }


def test_restore_needs_a_step_up_and_the_typed_confirmation(
    app, client, settings, people, backup_id
):
    ada = people["ada"]["headers"]
    url = f"/api/backups/{backup_id}/restore"
    token = client.post(
        url, json={"confirmation": f"RESTORE {backup_id}", "reason": "check the copy"}, headers=ada
    )
    assert token.status_code == 403 and token.json()["code"] == "step_up_required"
    trader = client.post(
        url,
        json={"confirmation": f"RESTORE {backup_id}", "reason": "check the copy"},
        headers=people["alice"]["headers"],
    )
    assert trader.status_code == 403

    allow_step_up(app)
    wrong = client.post(
        url, json={"confirmation": "restore", "reason": "check the copy"}, headers=ada
    )
    assert wrong.status_code == 422
    live_file, live_rows = Path(settings.state.path).stat().st_ino, _live_rows(settings)
    started = client.post(
        url, json={"confirmation": f"RESTORE {backup_id}", "reason": "check the copy"}, headers=ada
    )
    assert started.status_code == 202, started.text
    job = _wait(client, started.json()["id"], ada)
    assert job["status"] == "succeeded", job["error"]
    result = client.get(f"/api/backups/restores/{job['id']}/result", headers=ada).json()
    data_dir = Path(result["data_dir"])
    assert (data_dir / "state.sqlite").is_file() and (data_dir / "lake.duckdb").is_file()
    assert result["backup_id"] == backup_id and result["next_steps"]
    # The live data is never touched: the restore is staged beside it. The app
    # still writes its job and audit rows, so the file's bytes may change.
    assert Path(settings.state.path).stat().st_ino == live_file
    assert _live_rows(settings) == live_rows


# ---- audit (REQ-OPS-BAK-20) ---------------------------------------------------------


def _audit(settings, action: str) -> list[dict]:
    import json

    from stonks.store.state import SqliteState

    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT actor, target_kind, target_id, details_json FROM audit_log"
            " WHERE action = ? ORDER BY id",
            [action],
        )
    return [{**dict(r), "details": json.loads(r["details_json"])} for r in rows]


def test_starting_a_backup_is_audited_with_its_id_and_outcome(client, settings, people, tmp_path):
    settings.backup.dir = tmp_path / "backups"
    ada = people["ada"]["headers"]
    started = client.post("/api/backups", headers=ada)
    assert started.status_code == 202, started.text
    job = _wait(client, started.json()["id"], ada)
    assert job["status"] == "succeeded", job["error"]
    [row] = _audit(settings, "backup.create")
    assert row["actor"] == f"user:{people['ada']['id']}"
    assert row["target_kind"] == "backup"
    assert row["target_id"] == job["result"]["backup_id"]
    assert row["details"]["outcome"] == "succeeded"
    assert row["details"]["job_id"] == job["id"]


def test_a_failed_backup_is_audited_as_failed(app, settings, tmp_path, monkeypatch):
    from stonks.ops import disk

    settings.backup.dir = tmp_path / "backups"
    monkeypatch.setattr(disk, "disk_space", lambda p: disk.DiskSpace(total=10**12, free=10))
    services = app.state.services
    with pytest.raises(Exception, match="not enough free space"):
        services.backups.run(actor="user:ada")
    [row] = _audit(settings, "backup.create")
    assert row["actor"] == "user:ada" and row["target_id"] is None
    assert row["details"]["outcome"] == "failed"
    assert "not enough free space" in row["details"]["error"]


def test_pruning_writes_one_row_per_pruned_backup(app, settings, tmp_path):
    from stonks.ops.config import BackupRetention

    settings.backup.dir = tmp_path / "backups"
    settings.backup.retention = BackupRetention(daily=0, weekly=0, monthly=0)
    services = app.state.services
    first = services.backups.run(actor="service:scheduler").backup_id
    second = services.backups.run(actor="service:scheduler")
    assert second.pruned == [first]
    [row] = _audit(settings, "backup.prune")
    assert row["target_id"] == first and row["actor"] == "service:scheduler"
    assert row["details"]["outcome"] == "succeeded"
    assert row["details"]["kept"] == second.backup_id


def test_verify_and_restore_are_audited(app, client, settings, people, backup_id):
    ada = people["ada"]["headers"]
    ada_actor = f"user:{people['ada']['id']}"
    assert client.post(f"/api/backups/{backup_id}/verify", headers=ada).status_code == 200
    [verified] = _audit(settings, "backup.verify")
    assert (verified["actor"], verified["target_id"]) == (ada_actor, backup_id)
    assert verified["details"]["outcome"] == "succeeded"

    allow_step_up(app)
    url = f"/api/backups/{backup_id}/restore"
    started = client.post(
        url, json={"confirmation": f"RESTORE {backup_id}", "reason": "check the copy"}, headers=ada
    )
    job = _wait(client, started.json()["id"], ada)
    assert job["status"] == "succeeded", job["error"]
    [restored] = _audit(settings, "backup.restore")
    assert (restored["actor"], restored["target_id"]) == (ada_actor, backup_id)
    assert restored["details"]["outcome"] == "succeeded"
    assert restored["details"]["data_dir"]
    assert restored["details"]["reason"] == "check the copy"  # REQ-OPS-XC-8


def test_a_failed_verify_is_audited_as_failed(client, settings, people, backup_id):
    state_copy = Path(settings.backup.dir) / backup_id / "state" / "state.sqlite"
    state_copy.write_bytes(state_copy.read_bytes() + b"tampered")
    client.post(f"/api/backups/{backup_id}/verify", headers=people["ada"]["headers"])
    [row] = _audit(settings, "backup.verify")
    assert row["details"]["outcome"] == "failed"
    assert row["details"]["problems"]
