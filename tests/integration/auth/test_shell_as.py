"""``stonks --as <email>`` (REQ-ACCT-ROLE-11): shell commands act as the
bootstrap admin, or as a named admin so audit rows name the person. And
``stonks users reset-2fa --all`` (REQ-ACCT-OPS-7) after typed words."""

from __future__ import annotations

import pytest
from typer.testing import CliRunner

from stonks import cli_common
from stonks.accounts import DEFAULT_OWNER_ID, Role, UserRepository
from stonks.auth.passwords import PasswordHasher
from stonks.cli import app
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import FAST_HASHER, PASSWORD, add_user


@pytest.fixture
def state_path(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(tmp_path / "data"))
    (tmp_path / "data").mkdir()
    path = tmp_path / "data" / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    monkeypatch.setattr(PasswordHasher, "from_settings", lambda _settings: FAST_HASHER)
    yield path
    cli_common.set_acting_admin(None)


def _run(*args: str, input: str | None = None):
    return CliRunner().invoke(app, list(args), input=input)


def _actors(path, action: str) -> list[str]:
    with SqliteState(path) as state:
        rows = state.sql("SELECT actor FROM audit_log WHERE action = ? ORDER BY id", [action])
    return [r["actor"] for r in rows]


def test_without_as_the_shell_acts_as_the_operator(state_path):
    add_user(state_path, "bob@example.com", Role.TRADER)
    result = _run("users", "set-role", "--email", "bob@example.com", "--role", "viewer")
    assert result.exit_code == 0, result.output
    assert _actors(state_path, "user.role") == ["service:cli"]


def test_as_a_named_admin_puts_their_name_on_the_audit_row(state_path):
    admin = add_user(state_path, "ann@example.com", Role.ADMIN)
    add_user(state_path, "bob@example.com", Role.TRADER)
    result = _run(
        "--as", "Ann@Example.com", "users", "set-role", "--email", "bob@example.com",
        "--role", "viewer",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    assert _actors(state_path, "user.role") == [f"user:{admin}"]


def test_as_works_for_settings_and_the_principal_commands(state_path):
    admin = add_user(state_path, "ann@example.com", Role.ADMIN)
    listed = _run("--as", "ann@example.com", "users", "list")
    assert listed.exit_code == 0, listed.output
    key = "production.risk.max_weight_per_ticker"
    changed = _run("--as", "ann@example.com", "settings", "set", key, "0.2", "--reason", "test")
    assert changed.exit_code == 0, changed.output
    with SqliteState(state_path) as state:
        actors = {r["actor"] for r in state.sql("SELECT actor FROM audit_log")} - {"service:test"}
    assert actors == {f"user:{admin}"}


def test_as_names_the_admin_on_a_stop_trading_halt(state_path):
    admin = add_user(state_path, "ann@example.com", Role.ADMIN)
    result = _run(
        "--as", "ann@example.com", "halts", "kill", "--scope", "global", "--reason", "drill",
    )  # fmt: skip
    assert result.exit_code == 0, result.output
    with SqliteState(state_path) as state:
        actors = [r["tripped_by"] for r in state.sql("SELECT tripped_by FROM risk_halts")]
        audited = {r["actor"] for r in state.sql("SELECT actor FROM audit_log")} - {"service:test"}
    assert actors == [f"user:{admin}"]
    assert audited <= {f"user:{admin}"}


@pytest.mark.parametrize(
    ("email", "role", "status", "why"),
    [
        ("nobody@example.com", None, None, "no user"),
        ("tom@example.com", Role.TRADER, None, "not an admin"),
        ("dee@example.com", Role.ADMIN, "disabled", "not active"),
    ],
)
def test_as_refuses_anyone_but_an_active_admin(state_path, email, role, status, why):
    if role is not None:
        uid = add_user(state_path, email, role)
        if status:
            with SqliteState(state_path) as state:
                state.execute("UPDATE users SET status = ? WHERE id = ?", [status, uid])
    result = _run("--as", email, "users", "list")
    assert result.exit_code == 2
    assert why in result.output


def test_the_shell_principal_follows_as(state_path):
    from stonks.cli_common import shell_actor, shell_principal

    admin = add_user(state_path, "ann@example.com", Role.ADMIN)
    from stonks.cli_common import shell_scope

    cli_common.set_acting_admin(None)
    assert shell_principal().user_id == DEFAULT_OWNER_ID
    assert shell_actor() == "service:cli" and shell_scope().actor == "service:cli"
    cli_common.set_acting_admin("ann@example.com")
    principal = shell_principal()
    assert (principal.user_id, principal.role, principal.via) == (admin, Role.ADMIN, "cli")
    assert shell_actor() == f"user:{admin}"
    scope = shell_scope()
    assert scope.is_service and scope.actor == f"user:{admin}"


# ---- REQ-ACCT-OPS-7 ----------------------------------------------------------------------


def _enrolled(path, email: str) -> str:
    uid = add_user(path, email)
    with SqliteState(path) as state:
        state.execute(
            "UPDATE users SET totp_secret_enc = 'sb1:k0:lost', mfa_enrolled_at = ? WHERE id = ?",
            ["2026-09-26T12:00:00+00:00", uid],
        )
    return uid


def test_reset_every_second_factor_after_the_typed_words(state_path, monkeypatch):
    unattended = _run("users", "reset-2fa", "--all", input="RESET EVERY SECOND FACTOR\n")
    assert unattended.exit_code == 2  # nobody at a terminal (REQ-API-CLI-8)
    monkeypatch.setattr("stonks.cli_common.interactive", lambda: True)
    a = _enrolled(state_path, "alice@example.com")
    b = _enrolled(state_path, "bob@example.com")
    wrong = _run("users", "reset-2fa", "--all", input="yes\n")
    assert wrong.exit_code == 1 and "nothing was reset" in wrong.output
    with SqliteState(state_path) as state:
        assert (
            state.sql("SELECT COUNT(*) AS n FROM users WHERE mfa_enrolled_at IS NOT NULL")[0]["n"]
            == 2
        )

    result = _run("users", "reset-2fa", "--all", input="RESET EVERY SECOND FACTOR\n")
    assert result.exit_code == 0, result.output
    assert "2 people" in result.output
    with SqliteState(state_path) as state:
        rows = state.sql(
            "SELECT totp_secret_enc, mfa_enrolled_at FROM users WHERE id IN (?, ?)", [a, b]
        )
    assert all(r["totp_secret_enc"] is None and r["mfa_enrolled_at"] is None for r in rows)
    assert sorted(_actors(state_path, "auth.mfa.reset")) == ["service:cli", "service:cli"]


def test_reset_2fa_needs_an_email_or_all(state_path):
    result = _run("users", "reset-2fa")
    assert result.exit_code == 2
    both = _run("users", "reset-2fa", "--all", "--email", "a@example.com")
    assert both.exit_code == 2


def test_the_one_person_reset_still_works(state_path, monkeypatch):
    monkeypatch.setenv("STONKS_AUTH_PASSWORD", PASSWORD)
    assert _run("users", "bootstrap", "--email", "owner@example.com").exit_code == 0
    result = _run("users", "reset-2fa", "--email", "owner@example.com")
    assert result.exit_code == 0, result.output
    with SqliteState(state_path) as state:
        assert UserRepository(state).get(DEFAULT_OWNER_ID).email == "owner@example.com"
