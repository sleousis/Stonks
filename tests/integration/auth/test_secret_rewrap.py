"""Master key rotation (REQ-ACCT-SEC-2): add a new key first, re-wrap every
sealed secret (second factors, broker credentials, calendar links, queued
account emails) with one command, then drop the old key."""

from __future__ import annotations

import pyotp
import pytest
from typer.testing import CliRunner

from stonks.app.calendar_push import push_link_aad
from stonks.connections.service import credentials_aad
from stonks.security import KeyRing, Sealed, SecretBox, generate_key
from stonks.security.rewrap import rewrap, sealed_columns
from stonks.signup.mailer import BODY_AAD
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import Clock, add_user, enrol, make_service

OLD = f"k1:{generate_key()}"
NEW = f"k2:{generate_key()}"


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def _seed(db, box: SecretBox, clock: Clock) -> tuple[str, str]:
    """One enrolled second factor, one broker credential, one calendar link
    and one queued account email, all sealed under ``box``."""
    uid = add_user(db, "alice@example.com")
    svc = make_service(db, clock=clock, box=box)
    _, secret, _ = enrol(svc, "alice@example.com", clock)
    now = "2026-09-26T12:00:00+00:00"
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO broker_connections (id, user_id, provider, created_at, updated_at)"
            " VALUES ('con_1', ?, 'simulated', ?, ?)",
            [uid, now, now],
        )
        cred = box.seal(b'{"key": "secret"}', aad=credentials_aad("con_1"))
        state.execute(
            "INSERT INTO broker_credentials (connection_id, key_id, ciphertext, created_at)"
            " VALUES ('con_1', ?, ?, ?)",
            [cred.key_id, cred.token, now],
        )
        link = box.seal(b"refresh", aad=push_link_aad(uid, "google"))
        state.execute(
            "INSERT INTO calendar_push_links (user_id, provider, refresh_token_enc, connected_at)"
            " VALUES (?, 'google', ?, ?)",
            [uid, link.token, now],
        )
        body = box.seal(b"hello", aad=BODY_AAD)
        state.execute(
            "INSERT INTO account_emails (user_id, purpose, to_address, subject, body_sealed,"
            " next_attempt_at, created_at) VALUES (?, 'verify', 'a@example.com', 's', ?, ?, ?)",
            [uid, body.token, now, now],
        )
    return uid, secret


def _key_ids(db) -> set[str]:
    with SqliteState(db) as state:
        tokens = [
            state.sql("SELECT totp_secret_enc AS t FROM users WHERE totp_secret_enc IS NOT NULL"),
            state.sql("SELECT ciphertext AS t FROM broker_credentials"),
            state.sql("SELECT refresh_token_enc AS t FROM calendar_push_links"),
            state.sql("SELECT body_sealed AS t FROM account_emails"),
        ]
    return {Sealed.parse(r["t"]).key_id for rows in tokens for r in rows}


def test_every_sealed_column_is_registered():
    names = {c.name for c in sealed_columns()}
    assert names == {"second_factor", "broker_credentials", "calendar_links", "account_emails"}


def test_rewrap_moves_every_secret_to_the_new_key_and_the_old_key_can_go(db):
    clock = Clock()
    uid, secret = _seed(db, SecretBox(KeyRing.parse(OLD)), clock)
    both = SecretBox(KeyRing.parse(f"{NEW},{OLD}"))

    preview = _rewrap(db, both, dry_run=True)
    assert preview.rewrapped == 4 and _key_ids(db) == {"k1"}

    report = _rewrap(db, both)
    assert report.rewrapped == 4 and report.failed == 0
    assert report.keys_in_use == {"k2"}
    assert _key_ids(db) == {"k2"}
    with SqliteState(db) as state:
        (row,) = state.sql("SELECT key_id, rotated_at FROM broker_credentials")
        (audit,) = state.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'security.secrets_rewrapped'"
        )
    assert row["key_id"] == "k2" and row["rotated_at"] is not None
    assert audit["actor"] == "service:cli" and '"rewrapped": 4' in audit["details_json"]

    # The old key is dropped: everything still opens.
    only_new = SecretBox(KeyRing.parse(NEW))
    svc = make_service(db, clock=clock, box=only_new)
    login = svc.login("alice@example.com", "correct horse battery staple", ip="10.0.0.1")
    clock.advance(seconds=60)
    info = svc.session(login.session.token, unsafe=False)
    verified = svc.verify_mfa(info, code=pyotp.TOTP(secret).at(clock()))
    assert verified.session is not None and info.user.id == uid

    # A second run changes nothing and writes no audit row.
    again = _rewrap(db, both)
    assert again.rewrapped == 0 and again.current == 4


def test_a_secret_no_key_opens_is_counted_and_the_rest_still_move(db):
    clock = Clock()
    lost = SecretBox(KeyRing.parse(f"k0:{generate_key()}"))
    _seed(db, lost, clock)
    with SqliteState(db) as state:
        cred = SecretBox(KeyRing.parse(OLD)).seal(b"x", aad=credentials_aad("con_1"))
        state.execute(
            "UPDATE broker_credentials SET key_id = ?, ciphertext = ?", [cred.key_id, cred.token]
        )
    report = _rewrap(db, SecretBox(KeyRing.parse(f"{NEW},{OLD}")))
    assert report.rewrapped == 1 and report.failed == 3
    assert report.keys_in_use == {"k0", "k2"}


def test_the_shell_command_rewraps_and_names_the_acting_admin(db, tmp_path, monkeypatch):
    clock = Clock()
    _seed(db, SecretBox(KeyRing.parse(OLD)), clock)
    _point_shell_at(db, tmp_path, monkeypatch)
    monkeypatch.setenv("STONKS_SECRET_KEYS", f"{NEW},{OLD}")
    from stonks.cli import app

    result = CliRunner().invoke(app, ["security", "rewrap"])
    assert result.exit_code == 0, result.output
    assert "4 re-wrapped" in result.output and "k2" in result.output
    assert _key_ids(db) == {"k2"}


def test_the_shell_command_without_a_key_says_so(db, tmp_path, monkeypatch):
    _point_shell_at(db, tmp_path, monkeypatch)
    monkeypatch.delenv("STONKS_SECRET_KEYS", raising=False)
    monkeypatch.delenv("STONKS_SECRET_KEY_FILE", raising=False)
    from stonks.cli import app

    result = CliRunner().invoke(app, ["security", "rewrap"])
    assert result.exit_code == 2 and "STONKS_SECRET_KEYS" in result.output


def _rewrap(db, box: SecretBox, *, dry_run: bool = False):
    with SqliteState(db) as state:
        return rewrap(state, box, actor="service:cli", dry_run=dry_run)


def _point_shell_at(db, tmp_path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STONKS_DATA_DIR", str(db.parent))
