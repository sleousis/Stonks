"""``stonks users signups|approve|delete|export``: the shell side of open
sign-up and of the person's data."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks.auth.passwords import PasswordHasher
from stonks.cli import app
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import FAST_HASHER


@pytest.fixture
def state_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
        for uid, email, approval in (
            ("usr_wait", "wait@example.com", "pending"),
            ("usr_new", "new@example.com", None),
        ):
            state.execute(
                "INSERT INTO users (id, kind, email, display_name, role, timezone, created_at,"
                " origin, approval) VALUES (?, 'human', ?, ?, 'viewer', 'UTC',"
                " '2026-12-01T00:00:00+00:00', 'self', ?)",
                [uid, email, email.split("@")[0], approval],
            )
    monkeypatch.setattr(PasswordHasher, "from_settings", lambda _settings: FAST_HASHER)
    return path


def _run(*args: str):
    return CliRunner().invoke(app, ["users", *args], env={"COLUMNS": "300"})


def test_list_approve_and_delete(state_path):
    listed = _run("signups", "--pending")
    assert listed.exit_code == 0, listed.output
    assert "wait@example.com" in listed.output and "new@example.com" not in listed.output

    approved = _run("approve", "--email", "WAIT@example.com")
    assert approved.exit_code == 0, approved.output
    again = _run("approve", "--email", "wait@example.com")
    assert again.exit_code == 1 and "not waiting" in again.output

    reason = ("--reason", "asked by email")
    assert _run("delete", "--email", "new@example.com", *reason).exit_code == 2  # needs --yes
    assert _run("delete", "--email", "new@example.com", "--yes").exit_code != 0  # needs a reason
    deleted = _run("delete", "--email", "new@example.com", *reason, "--yes")
    assert deleted.exit_code == 0 and "purged" in deleted.output
    with SqliteState(state_path) as state:
        ids = {r["id"] for r in state.sql("SELECT id FROM users WHERE origin = 'self'")}
        approval = state.sql("SELECT approval FROM users WHERE id = 'usr_wait'")[0]["approval"]
    assert ids == {"usr_wait"} and approval == "approved"


def test_no_signups_says_so(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    with SqliteState(tmp_path / "data" / "state.sqlite") as state:
        state.migrate()
    result = _run("signups")
    assert result.exit_code == 0 and "No new sign-ups" in result.output


def test_an_admin_exports_one_persons_data(state_path, tmp_path):
    """REQ-ACCT-ID-11: the same zip as Download my data, audited."""
    import json
    import zipfile

    out = tmp_path / "wait.zip"
    result = _run("export", "--email", "wait@example.com", "--out", str(out))
    assert result.exit_code == 0, result.output
    with zipfile.ZipFile(out) as zf:
        users = json.loads(zf.read("users.json"))
        assert "csv/users.csv" in zf.namelist()
    assert users[0]["email"] == "wait@example.com"
    with SqliteState(state_path) as state:
        audit = state.sql(
            "SELECT actor, target_id FROM audit_log WHERE action = 'account.export.admin'"
        )
    assert [(r["actor"], r["target_id"]) for r in audit] == [("service:cli", "usr_wait")]
    missing = _run("export", "--email", "nobody@example.com", "--out", str(out))
    assert missing.exit_code == 1 and "no user" in missing.output
