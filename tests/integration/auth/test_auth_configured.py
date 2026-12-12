"""AuthService.is_configured: a first-time install has nobody who can sign
in yet, so the API answers ``not_configured`` (REQ-API-CORE-19)."""

from __future__ import annotations

import pytest

from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user, make_service


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


def test_a_fresh_install_is_not_configured(db):
    assert make_service(db).is_configured() is False


def test_the_shared_token_counts(db):
    assert make_service(db, legacy="tok").is_configured() is True


def test_a_user_with_a_password_counts(db):
    add_user(db, "a@example.com")
    assert make_service(db).is_configured() is True


def test_an_api_token_counts(db):
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('t1', 'usr_owner', 'mcp', 'h', '[\"read\"]', '2026-01-01')"
        )
    assert make_service(db).is_configured() is True


def test_a_revoked_token_does_not(db):
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at,"
            " revoked_at) VALUES ('t1', 'usr_owner', 'mcp', 'h', '[]', '2026-01-01',"
            " '2026-01-02')"
        )
    assert make_service(db).is_configured() is False
