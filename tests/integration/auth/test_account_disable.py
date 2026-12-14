"""Disable and role change take effect everywhere (REQ-ACCT-ROLE-15,
REQ-ACCT-OPS-6, REQ-ACCT-ID-15, REQ-NOTIF-SEC-3, REQ-QUAL-OPEN-22,
REQ-BOOKS-ROLE-4, REQ-UX-SEC-7): sessions, tokens, the Telegram link and
push devices all end at the disable, a demotion reaches a live session at
its next request, and a role change racing a disable leaves one
consistent result."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, PortfolioRepository, Role, Scope, UserRepository
from stonks.auth import NotAuthenticated
from stonks.auth.principal import ApiScope
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import Clock, add_user, enrol, make_service, session_principal

ADMIN = session_principal(DEFAULT_OWNER_ID, Role.ADMIN)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def svc(db, clock):
    return make_service(db, clock=clock)


def _sql(db, query: str, params=()):
    with SqliteState(db) as state:
        return [dict(r) for r in state.sql(query, list(params))]


def _link_telegram_and_push(db, uid: str) -> None:
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO telegram_links (chat_id, user_id, username, linked_at)"
            " VALUES ('chat-1', ?, 'alice', '2026-09-01T00:00:00+00:00')",
            [uid],
        )
        for device in ("psh_a", "psh_b"):
            state.execute(
                "INSERT INTO push_subscriptions (id, user_id, endpoint, p256dh, auth, created_at)"
                " VALUES (?, ?, ?, 'k', 'a', '2026-09-01T00:00:00+00:00')",
                [device, uid, f"https://push.example/{device}"],
            )


def test_disable_ends_sessions_tokens_telegram_and_push_devices_at_once(svc, db, clock):
    uid = add_user(db, "alice@example.com")
    session, _, _ = enrol(svc, "alice@example.com", clock)
    _, token = svc.create_token(session_principal(uid, Role.TRADER), name="mcp", scopes=["read"])
    _link_telegram_and_push(db, uid)

    svc.update_user(ADMIN, uid, status="disabled")

    with pytest.raises(NotAuthenticated):
        svc.principal_for_session(session.token, unsafe=False)
    with pytest.raises(NotAuthenticated):
        svc.principal_for_bearer(token)
    assert _sql(db, "SELECT * FROM telegram_links WHERE user_id = ?", [uid]) == []
    devices = _sql(db, "SELECT revoked_at, revoked_reason FROM push_subscriptions ORDER BY id")
    assert [d["revoked_reason"] for d in devices] == ["user_disabled", "user_disabled"]
    assert all(d["revoked_at"] for d in devices)
    actions = [r["action"] for r in _sql(db, "SELECT action FROM audit_log")]
    assert "telegram.unlink" in actions and "notify.push.revoke" in actions


def test_disable_from_the_shell_also_unlinks_and_revokes(svc, db):
    uid = add_user(db, "alice@example.com")
    _link_telegram_and_push(db, uid)
    svc.update_user_from_shell("alice@example.com", status="disabled")
    assert _sql(db, "SELECT * FROM telegram_links") == []
    assert _sql(db, "SELECT id FROM push_subscriptions WHERE revoked_at IS NULL") == []


def test_re_enable_brings_back_no_link_device_or_token(svc, db):
    uid = add_user(db, "alice@example.com")
    _, token = svc.create_token(session_principal(uid, Role.TRADER), name="mcp", scopes=["read"])
    _link_telegram_and_push(db, uid)
    svc.update_user(ADMIN, uid, status="disabled")
    svc.update_user(ADMIN, uid, status="active")
    assert _sql(db, "SELECT * FROM telegram_links") == []
    assert _sql(db, "SELECT id FROM push_subscriptions WHERE revoked_at IS NULL") == []
    with pytest.raises(NotAuthenticated):
        svc.principal_for_bearer(token)


def test_a_demotion_reaches_a_live_session_at_its_next_request(svc, db, clock):
    uid = add_user(db, "alice@example.com", role=Role.TRADER)
    session, _, _ = enrol(svc, "alice@example.com", clock)
    before = svc.principal_for_session(session.token, unsafe=False)
    assert before.role is Role.TRADER and before.has(ApiScope.TRADE)

    svc.update_user(ADMIN, uid, role=Role.VIEWER)

    after = svc.principal_for_session(session.token, unsafe=False)
    assert after.role is Role.VIEWER
    assert not after.has(ApiScope.TRADE)


def test_a_promotion_reaches_a_live_session_too(svc, db, clock):
    uid = add_user(db, "alice@example.com", role=Role.VIEWER)
    session, _, _ = enrol(svc, "alice@example.com", clock)
    svc.update_user(ADMIN, uid, role=Role.TRADER)
    assert svc.principal_for_session(session.token, unsafe=False).role is Role.TRADER


@pytest.mark.parametrize("rounds", range(5))
def test_a_role_change_racing_a_disable_leaves_one_consistent_result(tmp_path, rounds):
    path = tmp_path / f"race-{rounds}.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    svc = make_service(path)
    uid = add_user(path, "alice@example.com", role=Role.TRADER)
    _, token = svc.create_token(session_principal(uid, Role.TRADER), name="t", scopes=["read"])
    _link_telegram_and_push(path, uid)
    start = threading.Barrier(2)

    def demote() -> None:
        start.wait()
        svc.update_user(ADMIN, uid, role=Role.VIEWER)

    def disable() -> None:
        start.wait()
        svc.update_user(ADMIN, uid, status="disabled")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(demote), pool.submit(disable)]:
            future.result()

    [user] = _sql(path, "SELECT role, status FROM users WHERE id = ?", [uid])
    assert user == {"role": "viewer", "status": "disabled"}
    audit = _sql(path, "SELECT action FROM audit_log WHERE target_id = ? ORDER BY id", [uid])
    actions = [r["action"] for r in audit]
    assert actions.count("user.role") == 1
    assert actions.count("user.status") == 1
    assert _sql(path, "SELECT * FROM api_tokens WHERE revoked_at IS NULL") == []
    assert _sql(path, "SELECT * FROM telegram_links") == []
    assert _sql(path, "SELECT id FROM push_subscriptions WHERE revoked_at IS NULL") == []
    with pytest.raises(NotAuthenticated):
        svc.principal_for_bearer(token)


def test_two_parallel_disables_write_one_status_row(svc, db):
    uid = add_user(db, "alice@example.com")
    start = threading.Barrier(2)

    def disable() -> None:
        start.wait()
        svc.update_user(ADMIN, uid, status="disabled")

    with ThreadPoolExecutor(max_workers=2) as pool:
        for future in [pool.submit(disable), pool.submit(disable)]:
            future.result()
    audit = _sql(db, "SELECT action FROM audit_log WHERE target_id = ?", [uid])
    assert [r["action"] for r in audit].count("user.status") == 1


def test_books_stay_stored_while_disabled_and_come_back_on_enable(svc, db):
    uid = add_user(db, "alice@example.com")
    with SqliteState(db) as state:
        user = UserRepository(state).get(uid)
        book = PortfolioRepository(state).create(Scope.for_user(user), name="Mine")
    svc.update_user(ADMIN, uid, status="disabled")
    with SqliteState(db) as state:
        assert _sql(db, "SELECT id FROM portfolios WHERE id = ?", [book.id])  # still stored
        assert PortfolioRepository(state).list(Scope.for_user(user)) == []  # not readable
    svc.update_user(ADMIN, uid, status="active")
    with SqliteState(db) as state:
        ids = [p.id for p in PortfolioRepository(state).list(Scope.for_user(user))]
    assert book.id in ids
