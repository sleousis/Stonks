"""``stonks users signups|approve|delete``: the shell side of open sign-up."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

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
    monkeypatch.setattr("stonks.auth.service.PasswordHasher", lambda: FAST_HASHER)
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

    assert _run("delete", "--email", "new@example.com").exit_code == 1  # needs --yes
    deleted = _run("delete", "--email", "new@example.com", "--yes")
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
