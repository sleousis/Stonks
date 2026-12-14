"""``python -m stonks.ops backup | verify | restore | list | prune``."""

from __future__ import annotations

import os
import subprocess
import sys

import pytest
from typer.testing import CliRunner

from stonks.core.interval import Interval
from stonks.ops.commands import app
from stonks.store.lake import DuckDBLake
from stonks.store.state import SqliteState
from tests.integration.test_ops_backup import _bars


@pytest.fixture
def data_dir(tmp_path, monkeypatch):
    root = tmp_path / "data"
    with DuckDBLake(root / "lake.duckdb") as lake:
        lake.migrate()
        lake.upsert_bars(_bars("AAA.US", n=4), Interval.DAY_1)
    with SqliteState(root / "state.sqlite") as state:
        state.migrate()
    (root / "artifacts").mkdir()
    monkeypatch.setenv("STONKS_DATA_DIR", str(root))
    monkeypatch.chdir(tmp_path)  # no config/default.toml here
    return root


def _run(*args):
    return CliRunner().invoke(app, list(args))


def test_backup_list_verify_restore(data_dir, tmp_path):
    r = _run("backup")
    assert r.exit_code == 0, r.output
    backups = data_dir / "backups"
    [backup] = [p for p in backups.iterdir() if p.is_dir()]
    assert backup.name in r.output

    r = _run("list")
    assert r.exit_code == 0 and backup.name in r.output

    r = _run("verify", backup.name)
    assert r.exit_code == 0 and "OK" in r.output

    # Restore into the live data dir is refused ...
    r = _run("restore", backup.name)
    assert r.exit_code == 1
    assert "not empty" in r.output

    # ... an empty one works.
    target = tmp_path / "fresh"
    r = _run("restore", str(backup), "--data-dir", str(target), "--reason", "a test copy")
    assert r.exit_code == 0, r.output
    with DuckDBLake(target / "lake.duckdb", read_only=True) as lake:
        assert lake.count_rows("bars") == 4


def test_verify_reports_problems_with_exit_code(data_dir):
    assert _run("backup").exit_code == 0
    [backup] = [p for p in (data_dir / "backups").iterdir() if p.is_dir()]
    (backup / "state" / "state.sqlite").write_bytes(b"broken")
    r = _run("verify", str(backup))
    assert r.exit_code == 1
    assert "state/state.sqlite" in r.output


def test_backup_dest_and_no_prune(data_dir, tmp_path):
    dest = tmp_path / "elsewhere"
    r = _run("backup", "--dest", str(dest), "--no-prune")
    assert r.exit_code == 0, r.output
    assert any(p.name.startswith("stonks-") for p in dest.iterdir())


def test_unknown_backup_id(data_dir):
    r = _run("verify", "stonks-20000101T000000Z")
    assert r.exit_code == 1
    assert "no backup" in r.output


def test_module_entry_point_help():
    out = subprocess.run(
        [sys.executable, "-m", "stonks.ops", "--help"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONIOENCODING": "utf-8"},
        timeout=60,
    )
    assert out.returncode == 0
    for command in ("backup", "verify", "restore"):
        assert command in out.stdout


def _audit_rows(data_dir) -> list[tuple[str, str | None, str]]:
    import json

    with SqliteState(data_dir / "state.sqlite") as state:
        rows = state.sql(
            "SELECT actor, action, target_id, details_json FROM audit_log"
            " WHERE action LIKE 'backup.%' ORDER BY id"
        )
    return [
        (r["action"], r["target_id"], json.loads(r["details_json"])["outcome"]) for r in rows
    ], {r["actor"] for r in rows}


def test_cli_backup_verify_prune_and_restore_are_audited(data_dir, tmp_path, monkeypatch):
    """REQ-OPS-BAK-20 from the shell: each step writes a row, as cli:<user>."""
    monkeypatch.setattr("getpass.getuser", lambda: "ops")
    assert _run("backup").exit_code == 0
    [backup] = [p for p in (data_dir / "backups").iterdir() if p.is_dir()]
    assert _run("verify", backup.name).exit_code == 0
    (backup / "state" / "state.sqlite").write_bytes(b"broken")
    assert _run("verify", backup.name).exit_code == 1
    assert _run("restore", backup.name).exit_code == 1  # live data dir: refused
    rows, actors = _audit_rows(data_dir)
    assert rows == [
        ("backup.create", backup.name, "succeeded"),
        ("backup.verify", backup.name, "succeeded"),
        ("backup.verify", backup.name, "failed"),
        ("backup.restore", backup.name, "failed"),
    ]
    assert actors == {"cli:ops"}


def test_cli_prune_is_audited(data_dir, tmp_path, monkeypatch):
    monkeypatch.setattr("getpass.getuser", lambda: "ops")
    config = tmp_path / "keep-newest.toml"
    config.write_text("[backup.retention]\ndaily = 0\nweekly = 0\nmonthly = 0\n")
    assert _run("backup", "--no-prune").exit_code == 0
    assert _run("backup", "--no-prune").exit_code == 0
    r = _run("prune", "--config", str(config))
    assert r.exit_code == 0, r.output
    rows, _ = _audit_rows(data_dir)
    pruned = [row for row in rows if row[0] == "backup.prune"]
    assert len(pruned) == 1 and pruned[0][2] == "succeeded"


def test_a_cli_restore_and_prune_record_why(data_dir, tmp_path):
    """REQ-OPS-XC-8. A restore from a script without --reason still runs (the
    deployer's way back must not stop on an option), and its row says so."""
    import json

    assert _run("backup").exit_code == 0
    [backup] = [p for p in (data_dir / "backups").iterdir() if p.is_dir()]
    first, second = tmp_path / "one", tmp_path / "two"
    args = ("restore", str(backup), "--data-dir")
    assert _run(*args, str(first), "--reason", "bad ingest").exit_code == 0
    assert _run(*args, str(second)).exit_code == 0
    with SqliteState(data_dir / "state.sqlite") as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = 'backup.restore' ORDER BY id")
    reasons = [json.loads(r["details_json"])["reason"] for r in rows]
    assert reasons == ["bad ingest", "none given (restore from a script)"]
    assert {r["credential_kind"] for r in rows} == {"cli"}
