"""``audit_log`` names the credential and cannot be changed
(REQ-API-AUTH-15, REQ-QUAL-SEC-19)."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime

import pytest

from stonks.accounts import AuditLog
from stonks.accounts.credential import (
    AuditTrail,
    Credential,
    acting_through,
    audit_trail,
    bind_credential,
    current_credential,
    set_process_credential,
)
from stonks.store.state import SqliteState


@pytest.fixture
def state(tmp_path):
    with SqliteState(tmp_path / "s.sqlite") as db:
        db.migrate()
        yield db


def _through(state) -> list[tuple]:
    rows = state.sql("SELECT credential_kind, credential_id FROM audit_log ORDER BY id")
    return [tuple(r) for r in rows]


@pytest.mark.parametrize(
    "sql",
    [
        "UPDATE audit_log SET actor = 'user:someone_else'",
        "UPDATE audit_log SET credential_kind = 'session'",
        "DELETE FROM audit_log",
        "INSERT OR REPLACE INTO audit_log (id, actor, action, target_kind, created_at)"
        " SELECT MAX(id), 'x', 'x', 'x', 'x' FROM audit_log",
    ],
)
def test_no_statement_changes_a_row(state, sql):
    AuditLog(state).record("user:a", "user.role", "user", "b")
    [before] = state.sql("SELECT * FROM audit_log")
    with pytest.raises(sqlite3.IntegrityError, match="append-only"):
        state.execute(sql)
    [after] = state.sql("SELECT * FROM audit_log")
    assert tuple(after) == tuple(before)


def test_a_row_names_the_credential_of_its_block(state):
    log = AuditLog(state)
    with acting_through("telegram"):
        log.record("user:a", "kill", "risk_halt")
    with audit_trail():
        bind_credential("token", "tok_1")
        log.record("user:a", "order", "order")
        bind_credential("session", "0123456789abcdef")
        log.record("user:a", "order", "order")
    log.record("user:a", "order", "order", credential=Credential("assistant"))
    log.record("service:scheduler", "backup.create", "backup")
    assert _through(state) == [
        ("telegram", None),
        ("token", "tok_1"),
        ("session", "0123456789ab"),  # the start of the stored hash only
        ("assistant", None),
        (None, None),
    ]


def test_the_shell_is_a_credential(state):
    AuditLog(state).record("cli:ann", "backup.create", "backup")
    set_process_credential("cli")
    try:
        AuditLog(state).record("user:a", "order", "order")
        with audit_trail():  # a request inside the process is not the shell
            assert current_credential() is None
    finally:
        set_process_credential(None)
    assert _through(state) == [("cli", None), ("cli", None)]
    assert current_credential() is None


def test_rows_written_while_signing_in_do_not_count():
    trail = AuditTrail()
    trail.rows = 1
    trail.bind(Credential("token", "tok_1"))
    assert trail.rows == 0
    trail.rows = 2
    trail.bind(Credential("token", "tok_1"))  # bound again by a second dependency
    assert trail.rows == 2


def test_a_row_can_carry_its_own_time(state):
    AuditLog(state).record("user:a", "x", "y", at=datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC))
    assert state.sql("SELECT created_at FROM audit_log")[0][0] == "2026-01-02T03:04:05+00:00"


def test_a_shell_command_stamps_its_rows_and_cleans_up():
    from typer.testing import CliRunner

    from stonks.cli import app

    seen: list[Credential | None] = []

    @app.command("credential-probe", hidden=True)
    def probe() -> None:
        seen.append(current_credential())

    try:
        assert CliRunner().invoke(app, ["credential-probe"]).exit_code == 0
    finally:
        app.registered_commands.pop()
    assert seen == [Credential("cli")]
    assert current_credential() is None
