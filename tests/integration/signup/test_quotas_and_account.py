"""Per-person quotas, consents, account erasure, data export and the
daily cleanup job over a real state file."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import Role
from stonks.accounts.consents import ConsentService
from stonks.accounts.data_export import DataExportService
from stonks.accounts.erasure import AccountErasure, ErasureRefused
from stonks.quotas.service import QuotaExceeded, QuotaService, estimate_credits
from stonks.quotas.settings import QuotaSettings
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import add_user

NOW = datetime(2026, 12, 6, 12, 0, tzinfo=UTC)


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "state.sqlite"
    with SqliteState(path) as state:
        state.migrate()
    return path


@pytest.fixture
def factory(db):
    @contextmanager
    def make():
        with SqliteState(db) as state:
            yield state

    return make


# ---- quotas ------------------------------------------------------------------------


@pytest.fixture
def limits():
    return QuotaSettings(assistant_messages_per_day=2, vendor_credits_per_day=10)


@pytest.fixture
def quotas(factory, limits):
    clock = {"now": NOW}
    svc = QuotaService(factory, lambda: limits, clock=lambda: clock["now"])
    svc.clock = clock  # type: ignore[attr-defined]
    return svc


def test_a_daily_quota_stops_at_its_limit_and_resets_at_midnight(db, quotas):
    uid = add_user(db, "t@example.com", Role.TRADER)
    quotas.charge(uid, "assistant_messages_per_day")
    quotas.charge(uid, "assistant_messages_per_day")
    with pytest.raises(QuotaExceeded) as exc:
        quotas.charge(uid, "assistant_messages_per_day")
    err = exc.value
    assert (err.used, err.limit, err.http_status) == (2, 2, 429)
    assert err.headers is not None and int(err.headers["Retry-After"]) == 12 * 3600
    assert err.problem_extensions()["errors"][0]["code"] == "quota_exceeded"
    with pytest.raises(QuotaExceeded):
        quotas.charge(uid, "assistant_messages_per_day")
    with SqliteState(db) as state:
        rows = state.sql("SELECT * FROM audit_log WHERE action = 'quota.exceeded'")
    assert len(rows) == 1  # once per person, kind and day
    quotas.clock["now"] = NOW + timedelta(days=1)
    quotas.charge(uid, "assistant_messages_per_day")


def test_amounts_count_against_credit_quotas(db, quotas):
    uid = add_user(db, "t@example.com", Role.TRADER)
    quotas.charge(uid, "vendor_credits_per_day", 8)
    with pytest.raises(QuotaExceeded):
        quotas.charge(uid, "vendor_credits_per_day", 5)
    assert estimate_credits("1d", 3) == 3 and estimate_credits("5m", 3) == 15


def test_admins_and_ownerless_work_are_exempt(db, quotas):
    admin = add_user(db, "a@example.com", Role.ADMIN)
    for _ in range(5):
        quotas.charge(admin, "assistant_messages_per_day")
        quotas.charge(None, "assistant_messages_per_day")
    use = {q.kind: q for q in quotas.usage(admin)}
    assert use["assistant_messages_per_day"].limit is None


def test_overrides_raise_or_remove_a_limit(db, quotas):
    uid = add_user(db, "t@example.com", Role.TRADER)
    quotas.set_overrides(uid, {"assistant_messages_per_day": None}, actor="user:admin")
    for _ in range(5):
        quotas.charge(uid, "assistant_messages_per_day")
    quotas.set_overrides(uid, {"assistant_messages_per_day": 5}, actor="user:admin")
    with pytest.raises(QuotaExceeded):
        quotas.charge(uid, "assistant_messages_per_day")
    from stonks.app.errors import ValidationError

    with pytest.raises(ValidationError):
        quotas.set_overrides(uid, {"nope": 1}, actor="user:admin")
    with pytest.raises(ValidationError):
        quotas.set_overrides(uid, {"lab_jobs_per_day": -1}, actor="user:admin")


def test_lab_jobs_count_from_the_jobs_table(db, factory):
    uid = add_user(db, "t@example.com", Role.TRADER)
    svc = QuotaService(factory, lambda: QuotaSettings(lab_jobs_running=1), clock=lambda: NOW)
    svc.check(uid, "lab_jobs_running")
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO jobs (id, kind, status, params_json, created_at, owner_id)"
            " VALUES ('job_1', 'backtest', 'running', '{}', ?, ?)",
            [NOW.isoformat(), uid],
        )
    with pytest.raises(QuotaExceeded) as exc:
        svc.check(uid, "lab_jobs_running")
    assert exc.value.headers is None  # a standing limit has no reset time


# ---- consents ----------------------------------------------------------------------


def test_raising_a_version_makes_consent_due_again(db):
    uid = add_user(db, "t@example.com", Role.TRADER)
    v1 = {"terms": 1, "privacy": 1, "risk": 1}
    with SqliteState(db) as state:
        consents = ConsentService(state)
        assert set(consents.due(uid, v1)) == {"terms", "privacy", "risk"}
        consents.accept(uid, ["terms", "privacy", "risk"], v1, actor=f"user:{uid}")
        assert consents.due(uid, v1) == []
        assert consents.due(uid, v1 | {"terms": 2}) == ["terms"]
        with pytest.raises(sqlite3.DatabaseError):
            state.execute("UPDATE consents SET version = 9")  # append-only


# ---- erasure -------------------------------------------------------------------------


def test_erasure_scrubs_the_person_and_keeps_the_audit_trail(db, tmp_path):
    uid = add_user(db, "t@example.com", Role.TRADER)
    add_user(db, "admin@example.com", Role.ADMIN)
    with SqliteState(db) as state:
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor=f"user:{uid}", by="self"
        )
        row = state.sql("SELECT * FROM users WHERE id = ?", [uid])[0]
        assert row["email"] is None and row["password_hash"] is None
        assert row["status"] == "disabled" and row["deleted_at"] is not None
        actions = [r["action"] for r in state.sql("SELECT action FROM audit_log")]
        assert "account.deleted" in actions


def test_erasure_hands_the_persons_universes_to_an_admin(db, tmp_path):
    """REQ-DATA-GOV-6, REQ-UNIV-OPEN-6: universes outlive their maker. They
    pass to an admin, keep their sharing, and the audit row names them."""
    uid = add_user(db, "maker@example.com", Role.TRADER)
    admin = add_user(db, "boss@example.com", Role.ADMIN)
    with SqliteState(db) as state:
        for universe_id, shared in (("mine", 0), ("ours", 1)):
            state.execute(
                "INSERT INTO universe_access (universe_id, owner_id, shared, created_at,"
                " updated_at) VALUES (?, ?, ?, ?, ?)",
                [universe_id, uid, shared, NOW.isoformat(), NOW.isoformat()],
            )
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor=f"user:{admin}", by="admin"
        )
        rows = state.sql("SELECT universe_id, owner_id, shared FROM universe_access ORDER BY 1")
        audit = state.sql(
            "SELECT actor, details_json FROM audit_log WHERE action = 'account.deleted'"
        )[0]
    assert {r["universe_id"]: (r["owner_id"], r["shared"]) for r in rows} == {
        "mine": (admin, 0),
        "ours": (admin, 1),
    }
    details = json.loads(audit["details_json"])
    assert audit["actor"] == f"user:{admin}"  # the person who deleted the account
    assert details["universes_to"] == admin
    assert details["universes"] == ["mine", "ours"]


def test_a_self_deletion_hands_universes_to_an_active_admin(db, tmp_path):
    uid = add_user(db, "maker@example.com", Role.TRADER)
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO universe_access (universe_id, owner_id, shared, created_at,"
            " updated_at) VALUES ('mine', ?, 0, ?, ?)",
            [uid, NOW.isoformat(), NOW.isoformat()],
        )
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor=f"user:{uid}", by="self"
        )
        owner = state.sql("SELECT owner_id FROM universe_access")[0]["owner_id"]
        role = state.sql("SELECT role, status FROM users WHERE id = ?", [owner])[0]
    assert owner != uid
    assert (role["role"], role["status"]) == ("admin", "active")


def test_the_last_admin_cannot_be_erased(db):
    admin = "usr_owner"  # the migrated state's only admin
    with SqliteState(db) as state, pytest.raises(ErasureRefused) as exc:
        AccountErasure(state).erase(admin, actor=f"user:{admin}", by="self")
    assert exc.value.code == "last_admin"


# ---- data export -----------------------------------------------------------------------


def test_an_export_holds_the_persons_rows_without_secrets(db, factory, tmp_path):
    uid = add_user(db, "t@example.com", Role.TRADER)
    clock = {"now": NOW}
    svc = DataExportService(factory, data_dir=lambda: tmp_path, clock=lambda: clock["now"])
    info = svc.create(uid, actor=f"user:{uid}")
    assert info.status == "queued"
    svc.run(info.id)
    path = svc.download(uid, info.id)
    with zipfile.ZipFile(path) as zf:
        names = set(zf.namelist())
        users = json.loads(zf.read("users.json"))
    assert {"README.txt", "users.json"} <= names
    assert users[0]["email"] == "t@example.com" and "password_hash" not in users[0]
    other = add_user(db, "o@example.com", Role.TRADER)
    from stonks.app.errors import NotFoundError

    with pytest.raises(NotFoundError):
        svc.download(other, info.id)
    clock["now"] = NOW + timedelta(days=8)
    assert svc.expire() == {"expired": 1, "failed": 0}
    assert not path.exists()


# ---- cleanup job -----------------------------------------------------------------------


def test_the_cleanup_job_prunes_old_rows(db, tmp_path):
    from types import SimpleNamespace

    from stonks.config import AccountsConfig
    from stonks.signup.cleanup import run_cleanup

    old = (NOW - timedelta(days=40)).isoformat(timespec="seconds")
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO signup_attempts (kind, ip, created_at) VALUES ('signup', '1.2.3.4', ?)",
            [old],
        )
        state.execute(
            "INSERT INTO users (id, kind, email, display_name, role, timezone, created_at,"
            " origin) VALUES ('usr_old', 'human', 'old@example.com', 'Old', 'viewer', 'UTC',"
            " ?, 'self')",
            [old],
        )
    settings = SimpleNamespace(
        state=SimpleNamespace(path=db),
        auth=__import__("stonks.auth", fromlist=["AuthSettings"]).AuthSettings(),
        accounts=AccountsConfig(),
    )
    out = run_cleanup(settings, clock=lambda: NOW)
    assert out["attempts_pruned"] == 1 and out["purged_unverified"] == 1


def test_books_and_follows_count_what_is_on(db, factory):
    """Security review M5: archived books and switched-off follows are free."""
    uid = add_user(db, "t@example.com", Role.VIEWER)
    svc = QuotaService(
        factory,
        lambda: QuotaSettings(portfolios_active=1, subscriptions_active=1),
        clock=lambda: NOW,
    )
    svc.check(uid, "portfolios_active")
    svc.check(uid, "subscriptions_active")
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, base_currency, created_at)"
            " VALUES ('pf_a', ?, 'A', 'simulated', 'USD', ?)",
            [uid, NOW.isoformat()],
        )
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('s1', 'x.Y', '{}', 'active', ?, ?)",
            [NOW.isoformat(), NOW.isoformat()],
        )
        state.execute(
            "INSERT INTO subscriptions (id, user_id, strategy_id, mode, created_at, updated_at)"
            " VALUES ('sub_1', ?, 's1', 'notify', ?, ?)",
            [uid, NOW.isoformat(), NOW.isoformat()],
        )
    with pytest.raises(QuotaExceeded):
        svc.check(uid, "portfolios_active")
    with pytest.raises(QuotaExceeded):
        svc.check(uid, "subscriptions_active")
    with SqliteState(db) as state:
        state.execute("UPDATE portfolios SET status = 'archived' WHERE id = 'pf_a'")
        state.execute("UPDATE subscriptions SET enabled = 0 WHERE id = 'sub_1'")
    svc.check(uid, "portfolios_active")
    svc.check(uid, "subscriptions_active")


def test_erasure_keeps_orders_fills_and_the_feed_anonymised(db, tmp_path):
    """REQ-ACCT-ID-12, REQ-NOTIF-SEC-5 (Owner ACCT5, NOTIF9): orders, fills,
    the feed and audit rows stay under the pseudonymous id; personal data
    and the free text written on portfolios go."""
    uid = add_user(db, "t@example.com", Role.TRADER)
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO portfolios (id, owner_id, name, kind, created_at)"
            " VALUES ('pf_t', ?, 'My paper book', 'simulated', '2026-12-01')",
            [uid],
        )
        state.execute(
            "INSERT INTO strategies (id, class_path, params_json, status, created_at, updated_at)"
            " VALUES ('bh', 'm:C', '{}', 'active', '2026-12-01', '2026-12-01')"
        )
        state.execute(
            "INSERT INTO orders (client_id, tick_id, strategy_id, ticker, side, quantity,"
            " order_type, status, created_at, updated_at, portfolio_id)"
            " VALUES ('o1', NULL, 'bh', 'AAPL.US', 'buy', 10, 'market', 'filled',"
            " '2026-12-01T21:00:00', '2026-12-01T21:00:00', 'pf_t')"
        )
        state.execute(
            "INSERT INTO fills (order_client_id, ticker, quantity, price, fee, filled_at,"
            " portfolio_id) VALUES ('o1', 'AAPL.US', 10, 100, 0, '2026-12-01T21:00:00', 'pf_t')"
        )
        state.execute(
            "INSERT INTO journal_notes (portfolio_id, order_client_id, note, created_at,"
            " updated_at, author) VALUES ('pf_t', 'o1', 'bought because my cousin said so',"
            " '2026-12-01', '2026-12-01', ?)",
            [f"user:{uid}"],
        )
        state.execute(
            "INSERT INTO alerts (level, title, message, created_at, user_id)"
            " VALUES ('info', 'Filled AAPL.US', 'Bought 10', '2026-12-01', ?)",
            [uid],
        )
        AccountErasure(state, clock=lambda: NOW, data_dir=tmp_path).erase(
            uid, actor=f"user:{uid}", by="self"
        )
        assert state.sql("SELECT client_id FROM orders WHERE portfolio_id = 'pf_t'")
        assert state.sql("SELECT id FROM fills WHERE portfolio_id = 'pf_t'")
        feed = state.sql("SELECT user_id FROM alerts WHERE title = 'Filled AAPL.US'")
        assert [r["user_id"] for r in feed] == [uid]
        pf = state.sql("SELECT name, status, owner_id FROM portfolios WHERE id = 'pf_t'")[0]
        assert pf["name"] == "Deleted portfolio pf_t" and pf["status"] == "archived"
        assert pf["owner_id"] == uid
        assert not state.sql("SELECT 1 FROM journal_notes WHERE portfolio_id = 'pf_t'")
        user = state.sql("SELECT email, display_name FROM users WHERE id = ?", [uid])[0]
        assert user["email"] is None and user["display_name"] == "Deleted user"
        deleted = state.sql("SELECT details_json FROM audit_log WHERE action = 'account.deleted'")
        assert "alert feed" in deleted[0]["details_json"]
