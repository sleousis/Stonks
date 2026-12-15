"""Audit search is audited (REQ-ACCT-AUD-7), your own security history
(REQ-ACCT-AUD-4), a portfolio's audit trail for its owner (REQ-ACCT-AUD-5),
display name and email changes (REQ-ACCT-ID-10), token use and dormancy on
the users list (REQ-ACCT-ID-13) and a role change taking effect on the next
request (REQ-UX-ROLE-9), over HTTP."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.accounts.audit import AuditLog
from stonks.accounts.models import Mode
from stonks.accounts.portfolios import PortfolioRepository
from stonks.accounts.scope import Scope
from stonks.accounts.subscriptions import SubscriptionRepository
from stonks.auth.notices import notice_event
from stonks.signup.tokens import AccountTokens, LinkInvalid
from stonks.store.state import SqliteState
from tests.integration.app.test_api_auth import (  # noqa: F401 - fixtures
    _clean_fakes,
    _client,
    _sign_in,
    app,
    auth,
    box,
    remote,
)
from tests.integration.auth.helpers import add_user


def test_an_audit_search_and_export_are_audited(app, settings):  # noqa: F811
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    with _client(app) as a:
        _sign_in(a, "root@example.com")
        assert a.get("/api/audit", params={"action": "auth.", "limit": 50}).status_code == 200
        # Paging through the same search is not a new search.
        assert a.get("/api/audit", params={"action": "auth.", "offset": 50}).status_code == 200
        assert a.get("/api/audit/export", params={"action": "auth."}).status_code == 200
    with SqliteState(settings.state.path) as state:
        rows = state.sql(
            "SELECT action, details_json FROM audit_log WHERE action LIKE 'audit.%' ORDER BY id"
        )
    assert [r["action"] for r in rows] == ["audit.search", "audit.export"]
    assert '"action": "auth."' in rows[0]["details_json"]


def test_a_person_reads_their_own_security_history_only(app, settings):  # noqa: F811
    add_user(settings.state.path, "alice@example.com")
    add_user(settings.state.path, "bob@example.com")
    with _client(app) as b:
        _sign_in(b, "bob@example.com")
    with _client(app) as a:
        _sign_in(a, "alice@example.com")
        page = a.get("/api/audit/me", params={"limit": 2}).json()
        assert page["limit"] == 2 and page["total"] >= 2
        actions = {i["action"] for i in page["items"]}
        assert actions & {"auth.mfa.enrol", "auth.mfa.verify", "auth.login.password"}
        everything = a.get("/api/audit/me", params={"limit": 100}).json()["items"]
        ids = [i["id"] for i in everything]
        assert ids == sorted(ids, reverse=True)
        # Only this person's rows: never bob's sign-ins.
        # Only "you" or a role word: never another person's name or id.
        assert {i["by"] for i in everything} <= {"you", "an admin", "the system"}
        assert all("bob" not in i["details"] for i in everything)
        # Where it came from in words, never a bare address alone.
        assert all(i["place"] for i in everything if i["ip"])


def test_security_history_hides_the_admins_address_and_their_work_on_others(app, settings):  # noqa: F811
    alice = add_user(settings.state.path, "alice@example.com")
    root = add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    with SqliteState(settings.state.path) as state, state.transaction():
        log = AuditLog(state)
        log.record(
            f"user:{root}", "user.role", "user", alice, details={"by": root}, ip="203.0.113.9"
        )
        log.record(f"user:{alice}", "auth.login_failed", "user", alice, ip="198.51.100.7")
    with _client(app) as a:
        _sign_in(a, "alice@example.com")
        items = a.get("/api/audit/me", params={"limit": 100}).json()["items"]
    [role] = [i for i in items if i["action"] == "user.role"]
    # Told that an admin did it, never where that admin sits or who it was.
    assert role["by"] == "an admin"
    assert (role["ip"], role["place"], role["details"]) == (None, "", "{}")
    # A wrong password may be anyone, so it never says "you", and the address stays.
    [failed] = [i for i in items if i["action"] == "auth.login_failed"]
    assert (failed["by"], failed["ip"]) == ("someone signed out", "198.51.100.7")
    # What an admin does to another account is not the admin's own history.
    with _client(app) as r:
        _sign_in(r, "root@example.com")
        mine = r.get("/api/audit/me", params={"limit": 100}).json()["items"]
    assert mine and not [i for i in mine if i["action"] == "user.role"]


def test_a_portfolio_trail_is_for_its_owner_only(app, settings):  # noqa: F811
    alice = add_user(settings.state.path, "alice@example.com")
    add_user(settings.state.path, "bob@example.com")
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    with SqliteState(settings.state.path) as state:
        pf = PortfolioRepository(state).create(Scope(alice, Role.TRADER), name="Growth")
    with _client(app) as a:
        _sign_in(a, "alice@example.com")
        page = a.get(f"/api/audit/portfolios/{pf.id}").json()
        assert page["total"] >= 1
        assert {i["portfolio_id"] for i in page["items"]} == {pf.id}
    for other in ("bob@example.com", "root@example.com"):
        with _client(app) as c:
            _sign_in(c, other)
            assert c.get(f"/api/audit/portfolios/{pf.id}").status_code == 404


def test_a_portfolio_change_names_the_strategy_it_was_about(app, settings):  # noqa: F811
    """REQ-UX-AUDIT-1: "Strategy followed" says which one, in its own name."""
    alice = add_user(settings.state.path, "alice@example.com")
    now = "2026-01-01T00:00:00+00:00"
    with SqliteState(settings.state.path) as state:
        scope = Scope(alice, Role.TRADER)
        pf = PortfolioRepository(state).create(scope, name="Growth")
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('momentum_1a2b3c4d', 'x.Y', '{}', 'active', ?, ?)",
            [now, now],
        )
        SubscriptionRepository(state).subscribe(
            scope, portfolio_id=pf.id, strategy_id="momentum_1a2b3c4d", mode=Mode.PAPER
        )
    with _client(app) as a:
        _sign_in(a, "alice@example.com")
        [row, *_] = a.get(f"/api/audit/portfolios/{pf.id}").json()["items"]
    assert row["action"] == "subscription.create"
    assert row["target_name"] == "Momentum 1a2b"


def test_a_person_changes_their_display_name(app, settings):  # noqa: F811
    uid = add_user(settings.state.path, "alice@example.com")
    with _client(app) as a:
        s = _sign_in(a, "alice@example.com")
        bad = a.patch("/api/auth/me", json={"display_name": "  "}, headers=s["csrf"])
        assert bad.status_code == 422
        resp = a.patch("/api/auth/me", json={"display_name": "Alice B"}, headers=s["csrf"])
        assert resp.status_code == 200, resp.text
        assert resp.json()["display_name"] == "Alice B"
        assert a.get("/api/auth/me").json()["display_name"] == "Alice B"
    with SqliteState(settings.state.path) as state:
        [row] = state.sql(
            "SELECT actor, target_id FROM audit_log WHERE action = 'user.display_name'"
        )
    assert (row["actor"], row["target_id"]) == (f"user:{uid}", uid)


def test_an_admin_changes_an_email_with_a_notice_and_an_audit_row(app, settings, auth):  # noqa: F811
    sent = []
    # The app wires the notification router here (test_the_app_wires_security_notices).
    auth._notifier = lambda state, notice: sent.append(notice)
    alice = add_user(settings.state.path, "alice@example.com")
    add_user(settings.state.path, "bob@example.com")
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    with _client(app) as t:
        s = _sign_in(t, "alice@example.com")
        refused = t.put(
            f"/api/auth/users/{alice}/email", json={"email": "a@x.org"}, headers=s["csrf"]
        )
        assert refused.status_code == 403
    with SqliteState(settings.state.path) as state, state.transaction():
        link = AccountTokens(state).issue(alice, "reset_password", timedelta(hours=1))
    with _client(app) as a:
        s = _sign_in(a, "root@example.com")
        url = f"/api/auth/users/{alice}/email"
        taken = a.put(url, json={"email": "BOB@example.com"}, headers=s["csrf"])
        assert taken.status_code == 409
        bad = a.put(url, json={"email": "not-an-email"}, headers=s["csrf"])
        assert bad.status_code in (400, 422)
        done = a.put(url, json={"email": "Alice.New@Example.com"}, headers=s["csrf"])
        assert done.status_code == 200, done.text
        assert done.json()["email"] == "alice.new@example.com"
    with SqliteState(settings.state.path) as state:
        [row] = state.sql("SELECT target_id FROM audit_log WHERE action = 'user.email'")
        # A link sent to the old address stops working.
        with pytest.raises(LinkInvalid), state.transaction():
            AccountTokens(state).spend(link, "reset_password")
    assert row["target_id"] == alice
    told = [n for n in sent if n.kind == "email_changed"]
    assert [n.user_id for n in told] == [alice]
    assert notice_event(told[0]).urgency == "high"


def test_users_list_shows_token_use_and_dormancy(app, settings):  # noqa: F811
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    old = add_user(settings.state.path, "old@example.com")
    used = add_user(settings.state.path, "used@example.com")
    long_ago = (datetime.now(UTC) - timedelta(days=200)).isoformat(timespec="seconds")
    recent = (datetime.now(UTC) - timedelta(days=3)).isoformat(timespec="seconds")
    with SqliteState(settings.state.path) as state:
        state.execute(
            "UPDATE users SET created_at = ?, last_login_at = ? WHERE id IN (?, ?)",
            [long_ago, long_ago, old, used],
        )
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at,"
            " last_used_at) VALUES ('tok_1', ?, 'bot', 'h1', '[\"read\"]', ?, ?)",
            [used, long_ago, recent],
        )
    with _client(app) as a:
        _sign_in(a, "root@example.com")
        items = {u["id"]: u for u in a.get("/api/auth/users").json()["items"]}
    assert items[old]["dormant"] is True
    assert items[old]["last_token_used_at"] is None
    assert items[used]["dormant"] is False
    assert items[used]["last_token_used_at"] == recent


def test_a_role_change_takes_effect_on_the_next_request(app, settings):  # noqa: F811
    add_user(settings.state.path, "root@example.com", role=Role.ADMIN)
    other = add_user(settings.state.path, "deputy@example.com", role=Role.ADMIN)
    with _client(app) as root, _client(app) as deputy:
        s = _sign_in(root, "root@example.com")
        _sign_in(deputy, "deputy@example.com")
        assert deputy.get("/api/audit").status_code == 200
        demoted = root.patch(f"/api/auth/users/{other}", json={"role": "trader"}, headers=s["csrf"])
        assert demoted.status_code == 200, demoted.text
        refused = deputy.get("/api/audit")
        assert refused.status_code == 403
        assert refused.json()["code"] == "forbidden"
        assert deputy.get("/api/auth/me").json()["role"] == "trader"
