"""The daily account cleanup goes on after a record it cannot handle and
says so (REQ-ACCT-SIGNUP-26, REQ-ACCT-REG-9)."""

from __future__ import annotations

from contextlib import contextmanager
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

from stonks.accounts import Role
from stonks.accounts.data_export import DataExportService
from stonks.accounts.deletion import AccountDeletion
from stonks.accounts.erasure import AccountErasure
from stonks.auth import AuthSettings
from stonks.auth.notices import SecurityNotice, configured_notifier
from stonks.config import AccountsConfig
from stonks.scheduling.jobs import cleanup_outcome
from stonks.signup import cleanup
from stonks.signup.service import SignupService
from stonks.signup.settings import SignupSettings
from stonks.store.state import SqliteState
from tests.fakes.signup import FakeCaptcha, FakeMailer
from tests.integration.auth.helpers import (
    PASSWORD,
    Clock,
    add_user,
    make_service,
    session_principal,
)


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
def factory(db):
    @contextmanager
    def make():
        with SqliteState(db) as state:
            yield state

    return make


@pytest.fixture
def notices():
    return []


@pytest.fixture
def svc(db, clock, factory, notices):
    """The sign-up service with the notifier the app uses."""
    send = configured_notifier()

    def notifier(state, notice):
        notices.append(notice)
        send(state, notice)

    auth = make_service(db, clock=clock, notifier=notifier)
    return SignupService(
        factory,
        auth=auth,
        settings=lambda: SignupSettings(),
        mailer=FakeMailer(),
        captcha=lambda s: FakeCaptcha(),
        publish=lambda state, event: None,
        clock=clock,
        data_dir=lambda: db.parent,
    )


def _sign_up(svc, email: str, password: str = PASSWORD) -> None:
    svc.sign_up(
        email=email,
        display_name="Ada Lovelace",
        password=password,
        accept_terms=True,
        accept_risk=True,
        ip="10.0.0.1",
    )


def _run(db, clock):
    settings = SimpleNamespace(
        state=SimpleNamespace(path=db), auth=AuthSettings(), accounts=AccountsConfig()
    )
    return cleanup.run_cleanup(settings, clock=clock)


def _id(db, email: str) -> str:
    with SqliteState(db) as state:
        return state.sql("SELECT id FROM users WHERE email = ?", [email])[0]["id"]


def _emails(db) -> set[str]:
    with SqliteState(db) as state:
        return {r["email"] for r in state.sql("SELECT email FROM users WHERE origin = 'self'")}


def _notice_in_feed(db, uid: str) -> None:
    with SqliteState(db) as state:
        configured_notifier()(state, SecurityNotice(uid, "password_reset"))
        assert state.sql("SELECT 1 FROM alerts WHERE user_id = ?", [uid])


def _count(db, table: str, uid: str) -> int:
    with SqliteState(db) as state:
        return state.sql(f"SELECT COUNT(*) AS n FROM {table} WHERE user_id = ?", [uid])[0]["n"]


def _old_attempt(db, clock) -> None:
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO signup_attempts (kind, ip, created_at) VALUES ('signup', '1.2.3.4', ?)",
            [(clock() - timedelta(days=60)).isoformat(timespec="seconds")],
        )


# ---- unconfirmed accounts -----------------------------------------------------------


def test_an_unconfirmed_account_is_removed_after_the_window(svc, db, clock):
    _sign_up(svc, "ada@example.com")
    _sign_up(svc, "ada@example.com", "another long passphrase 42")
    clock.advance(days=8)
    out = _run(db, clock)
    assert out["purged_unverified"] == 1 and out["failed"] == []
    assert _emails(db) == set()


def test_signing_up_again_sends_no_password_notice(svc, db, notices):
    _sign_up(svc, "ada@example.com")
    _sign_up(svc, "ada@example.com", "another long passphrase 42")
    assert notices == []
    assert _count(db, "alerts", _id(db, "ada@example.com")) == 0


def test_the_feed_of_a_removed_account_goes_with_it(svc, db, clock):
    _sign_up(svc, "ada@example.com")
    uid = _id(db, "ada@example.com")
    _notice_in_feed(db, uid)
    clock.advance(days=8)
    assert svc.purge_unverified() == {"purged": 1, "failed": 0}
    for table in ("alerts", "notification_outbox", "notification_deliveries"):
        assert _count(db, table, uid) == 0


def test_an_admin_can_delete_a_waiting_account_with_a_feed(svc, db):
    _sign_up(svc, "ada@example.com")
    uid = _id(db, "ada@example.com")
    _notice_in_feed(db, uid)
    admin = session_principal(add_user(db, "admin@example.com", Role.ADMIN), Role.ADMIN)
    assert svc.delete_account(admin, uid, reason="asked by email") == "purged"
    assert _emails(db) == set()


def test_an_account_that_cannot_be_removed_is_kept_and_reported(svc, db, clock):
    for name in ("a", "b", "c"):
        _sign_up(svc, f"{name}@example.com")
    with SqliteState(db) as state:
        state.execute(
            "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at)"
            " VALUES ('tok_1', ?, 'x', 'h', '[]', ?)",
            [_id(db, "b@example.com"), clock().isoformat()],
        )
    clock.advance(days=8)
    _old_attempt(db, clock)
    out = _run(db, clock)
    assert _emails(db) == {"b@example.com"}
    assert out["purged_unverified"] == 2 and out["failed"] == ["unverified_accounts"]
    assert out["attempts_pruned"] >= 1
    assert cleanup_outcome(out).status == "failed"
    with SqliteState(db) as state:
        purged = state.sql("SELECT 1 FROM audit_log WHERE action = 'signup.purged'")
    assert len(purged) == 2  # none for the account that stayed


# ---- the other steps ------------------------------------------------------------------


def test_a_due_deletion_that_fails_does_not_hold_up_the_next(db, clock, monkeypatch):
    first = add_user(db, "a@example.com", Role.TRADER)
    second = add_user(db, "b@example.com", Role.TRADER)
    with SqliteState(db) as state:
        for uid in (first, second):
            AccountDeletion(state, clock=clock).request(uid, actor=f"user:{uid}")
    real = AccountErasure.erase

    def erase(self, user_id, **kw):
        if user_id == first:
            raise RuntimeError("broken")
        return real(self, user_id, **kw)

    monkeypatch.setattr(AccountErasure, "erase", erase)
    clock.advance(days=8)
    out = _run(db, clock)
    assert out["accounts_erased"] == 1 and out["failed"] == ["account_deletions"]
    with SqliteState(db) as state:
        rows = {r["id"]: r["deleted_at"] for r in state.sql("SELECT id, deleted_at FROM users")}
        due = state.sql("SELECT deletion_due_at AS due FROM users WHERE id = ?", [first])
    assert rows[first] is None and rows[second] is not None
    assert due[0]["due"] is not None  # tried again on the next run


def test_an_export_file_in_use_does_not_hold_up_the_next(db, clock, factory, monkeypatch):
    uid = add_user(db, "t@example.com", Role.TRADER)
    old = (clock() - timedelta(days=2)).isoformat(timespec="seconds")
    with SqliteState(db) as state:
        for name in ("one", "two"):
            (db.parent / f"{name}.zip").write_bytes(b"x")
            state.execute(
                "INSERT INTO account_exports (id, user_id, status, path, created_at, expires_at)"
                " VALUES (?, ?, 'ready', ?, ?, ?)",
                [name, uid, f"{name}.zip", old, old],
            )
    real = Path.unlink

    def unlink(self, missing_ok=False):
        if self.name == "one.zip":
            raise PermissionError("in use")
        real(self, missing_ok=missing_ok)

    monkeypatch.setattr(Path, "unlink", unlink)
    svc = DataExportService(factory, data_dir=lambda: db.parent, clock=clock)
    assert svc.expire() == {"expired": 1, "failed": 1}
    with SqliteState(db) as state:
        left = {r["id"]: r["status"] for r in state.sql("SELECT id, status FROM account_exports")}
    assert left == {"one": "ready", "two": "expired"}
    out = _run(db, clock)
    assert out["failed"] == ["data_exports"]


def test_a_step_that_fails_is_reported_and_the_rest_run(db, clock, monkeypatch):
    def broken(self, **kw):
        raise RuntimeError("private detail")

    monkeypatch.setattr(SignupService, "purge_unverified", broken)
    _old_attempt(db, clock)
    out = _run(db, clock)
    assert out["attempts_pruned"] == 1 and out["failed"] == ["unverified_accounts"]
    outcome = cleanup_outcome(out)
    assert outcome.status == "failed" and "private detail" not in str(outcome.detail)


def test_a_clean_run_succeeds(db, clock):
    outcome = cleanup_outcome(_run(db, clock))
    assert outcome.status == "succeeded" and "failed" not in outcome.detail
