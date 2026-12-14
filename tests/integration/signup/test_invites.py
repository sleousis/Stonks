"""An admin invites a person with a one-time link instead of a password
(REQ-UX-HELP-8)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, Role
from stonks.app.errors import ConflictError, FieldError
from stonks.auth import InvalidCredentials
from stonks.auth.errors import StepUpRequired
from stonks.signup.errors import LinkRefused
from stonks.store.state import SqliteState
from tests.integration.auth.helpers import PASSWORD, session_principal
from tests.integration.signup.test_signup_service import (  # noqa: F401 - fixtures
    auth,
    captcha,
    cfg,
    clock,
    db,
    mailer,
    published,
    svc,
)

ADMIN = session_principal(DEFAULT_OWNER_ID, Role.ADMIN)
EMAIL = "ida@example.com"


def _invite(svc):  # noqa: F811
    return svc.invite(ADMIN, email=EMAIL, display_name="Ida", role=Role.TRADER)


def _row(db):  # noqa: F811
    with SqliteState(db) as state:
        return dict(state.sql("SELECT * FROM users WHERE email = ?", [EMAIL])[0])


def test_an_invite_is_mailed_and_sets_the_first_password(svc, db, auth, mailer):  # noqa: F811
    invite = _invite(svc)
    assert invite.emailed and invite.link is None and invite.person.invited
    sent = mailer.last("invite")
    assert sent.to == EMAIL and "https://stonks.test/password/invite#t=" in sent.email.body
    with pytest.raises(InvalidCredentials):
        auth.login(EMAIL, PASSWORD, ip="10.0.0.1")

    with pytest.raises(FieldError):  # a refused password keeps the link
        svc.accept_invite(sent.token(), "short")
    svc.accept_invite(sent.token(), PASSWORD)
    assert auth.login(EMAIL, PASSWORD, ip="10.0.0.1").next_step == "enrol"
    assert _row(db)["must_change_password"] == 0  # their own choice
    assert not auth.sign_in_info_for(invite.person.user.id).invited
    with pytest.raises(LinkRefused) as used:
        svc.accept_invite(sent.token(), "another long password 9")
    assert used.value.code == "link_used"
    with SqliteState(db) as state:
        log = [dict(r) for r in state.sql("SELECT * FROM audit_log")]
    assert {"auth.invite.create", "auth.invite.accept"} <= {r["action"] for r in log}
    assert sent.token() not in str(log) and EMAIL not in str(log)


def test_without_email_the_admin_gets_the_link_once(svc, mailer):  # noqa: F811
    mailer.works = False
    invite = _invite(svc)
    assert not invite.emailed and not mailer.sent
    assert invite.link is not None and invite.link.startswith("/password/invite#t=")
    svc.accept_invite(invite.link.split("#t=")[1], PASSWORD)


def test_a_new_invite_replaces_the_old_one(svc, mailer):  # noqa: F811
    person = _invite(svc).person
    old = mailer.last("invite").token()
    svc.invite_again(ADMIN, person.user.id)
    with pytest.raises(LinkRefused) as gone:
        svc.accept_invite(old, PASSWORD)
    assert gone.value.code == "link_invalid"
    svc.accept_invite(mailer.last("invite").token(), PASSWORD)
    with pytest.raises(ConflictError):  # nothing waits any more
        svc.invite_again(ADMIN, person.user.id)


def test_an_invite_expires(svc, mailer, clock, cfg):  # noqa: F811
    _invite(svc)
    clock.advance(hours=cfg.invite_link_hours + 1)
    with pytest.raises(LinkRefused) as gone:
        svc.accept_invite(mailer.last("invite").token(), PASSWORD)
    assert gone.value.code == "link_invalid"


def test_a_password_or_a_disable_ends_the_invite(svc, auth, mailer):  # noqa: F811
    person = _invite(svc).person.user.id
    auth.reset_password(ADMIN, person, "set by the admin instead 7")
    with pytest.raises(LinkRefused):
        svc.accept_invite(mailer.last("invite").token(), PASSWORD)

    other = svc.invite(ADMIN, email="o@example.com", display_name="O", role=Role.VIEWER).person
    auth.update_user(ADMIN, other.user.id, status="disabled")
    with pytest.raises(LinkRefused):
        svc.accept_invite(mailer.last("invite").token(), PASSWORD)


def test_a_reset_link_is_not_an_invite(svc, mailer):  # noqa: F811
    _invite(svc)
    svc.forgot_password(EMAIL)
    with pytest.raises(LinkRefused):
        svc.accept_invite(mailer.last("reset").token(), PASSWORD)


def test_inviting_needs_an_admin_with_a_fresh_code_and_a_new_address(svc):  # noqa: F811
    stale = session_principal(DEFAULT_OWNER_ID, Role.ADMIN, mfa_fresh=False)
    with pytest.raises(StepUpRequired):
        svc.invite(stale, email=EMAIL, display_name="Ida", role=Role.TRADER)
    _invite(svc)
    with pytest.raises(ConflictError):
        _invite(svc)


def test_the_people_portal_says_where_the_invite_stands(svc, db, auth):  # noqa: F811
    from stonks.auth.settings import AuthSettings
    from stonks.people.base import CheckContext, Person
    from stonks.people.registry import run_checks
    from stonks.people.settings import PeopleSettings

    uid = _invite(svc).person.user.id
    info = auth.sign_in_info_for(uid)
    person = Person(info.user, info.mfa_enrolled, info.invited)

    def codes(now):
        with SqliteState(db) as state:
            ctx = CheckContext(state, now, PeopleSettings(), AuthSettings(), {}, {}, True)
            return [f.problem.code for f in run_checks(ctx, [person]).findings.get(uid, [])]

    start = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
    assert "invite_waiting" in codes(start) and "no_authenticator" not in codes(start)
    assert "invite_expired" in codes(start + timedelta(days=30))
