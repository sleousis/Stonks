"""Passkeys and phone biometrics as the second factor (REQ-ACCT-MFA-9,
REQ-UX-PHONE-11), driven by a virtual authenticator."""

from __future__ import annotations

import copy
from datetime import datetime

import pytest

from stonks.accounts import DEFAULT_OWNER_ID, Role, UserRepository
from stonks.app.errors import ConflictError, NotFoundError, ValidationError
from stonks.auth import InvalidCredentials, PermissionDenied, Principal, StepUpRequired
from stonks.auth.passkeys import RelyingParty
from stonks.auth.service import SessionInfo
from stonks.store.state import SqliteState

from .helpers import PASSWORD, Clock, add_user, enrol, make_service, session_principal
from .virtual_authenticator import VirtualAuthenticator, b64url

RP = RelyingParty(id="stonks.test", name="Stonks", origins=("https://stonks.test",))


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


def _audit(db, action: str) -> list:
    with SqliteState(db) as state:
        return state.sql("SELECT * FROM audit_log WHERE action = ? ORDER BY id", [action])


def _signed_in(svc, db, clock, email="alice@example.com"):
    """A user with TOTP; returns (user id, fresh session principal, recovery codes)."""
    uid = add_user(db, email)
    session, _, codes = enrol(svc, email, clock)
    return uid, svc.principal_for_session(session.token, unsafe=False), codes


def _with_passkey(svc, db, clock, email="alice@example.com"):
    """A user with TOTP and one passkey; returns (user id, principal, phone)."""
    uid, principal, _ = _signed_in(svc, db, clock, email)
    phone = VirtualAuthenticator()
    options = svc.passkey_registration_options(principal, RP)
    svc.add_passkey(principal, RP, phone.create(options), name="Phone")
    return uid, principal, phone


def _pending(svc, email="alice@example.com"):
    login = svc.login(email, PASSWORD, ip="10.0.0.1")
    return login, svc.session(login.session.token, unsafe=False)


def _session_info(db, id_hash: str) -> SessionInfo:
    with SqliteState(db) as state:
        [row] = state.sql("SELECT * FROM sessions WHERE id_hash = ?", [id_hash])
        user = UserRepository(state).get(row["user_id"])
    return SessionInfo(
        id_hash=id_hash,
        user=user,
        created_at=datetime.fromisoformat(row["created_at"]),
        mfa_verified_at=datetime.fromisoformat(row["mfa_verified_at"]),
    )


def test_passkey_signs_in_as_the_second_factor(svc, db, clock):
    uid, principal, phone = _with_passkey(svc, db, clock)
    [key] = svc.list_passkeys(principal)
    login, info = _pending(svc)
    assert login.next_step == "verify"
    assert login.passkey is True
    options = svc.passkey_options(info, RP)
    assert options["rpId"] == "stonks.test"
    assert [c["id"] for c in options["allowCredentials"]] == [key.id]
    result = svc.verify_passkey(info, RP, phone.get(options), ip="10.0.0.1")
    assert result.method == "passkey"
    assert result.session is not None
    signed_in = svc.principal_for_session(result.session.token, unsafe=False)
    assert signed_in.user_id == uid and signed_in.mfa_fresh
    assert _audit(db, "auth.passkey.add")
    assert '"passkey"' in _audit(db, "auth.mfa.verify")[-1]["details_json"]
    [key] = svc.list_passkeys(signed_in)
    assert key.last_used_at is not None


def test_passkey_listing_has_no_secrets(svc, db, clock):
    _, principal, _ = _with_passkey(svc, db, clock)
    [key] = svc.list_passkeys(principal)
    assert key.name == "Phone"
    assert key.backed_up is True
    assert key.last_used_at is None
    assert not hasattr(key, "public_key")


def test_registration_needs_a_fresh_second_factor_in_the_browser(svc, db, clock):
    uid = add_user(db, "alice@example.com")
    session, _, _ = enrol(svc, "alice@example.com", clock)
    clock.advance(minutes=11)
    stale = svc.principal_for_session(session.token, unsafe=False)
    assert not stale.mfa_fresh
    with pytest.raises(StepUpRequired):
        svc.passkey_registration_options(stale, RP)
    token = Principal.create(  # not a browser session
        user_id=uid,
        kind="human",
        role=Role.TRADER,
        scopes=session_principal(uid, Role.TRADER).scopes,
        mfa_fresh=True,
        via="token",
        credential_id="tok_1",
    )
    with pytest.raises((StepUpRequired, PermissionDenied)):
        svc.passkey_registration_options(token, RP)


def test_one_authenticator_is_registered_once(svc, db, clock):
    _, principal, phone = _with_passkey(svc, db, clock)
    options = svc.passkey_registration_options(principal, RP)
    assert [c["id"] for c in options["excludeCredentials"]] == [b64url(phone.credentials[0].id)]
    # A browser that ignored the exclude list sends the same credential.
    response = VirtualAuthenticator().create(
        {**options, "excludeCredentials": []}, credential_id=phone.credentials[0].id
    )
    with pytest.raises(ConflictError):
        svc.add_passkey(principal, RP, response, name="Copy")
    assert len(svc.list_passkeys(principal)) == 1


def test_registration_challenge_is_single_use_and_expires(svc, db, clock):
    _, principal, _ = _signed_in(svc, db, clock)
    phone = VirtualAuthenticator()
    options = svc.passkey_registration_options(principal, RP)
    clock.advance(minutes=6)
    with pytest.raises(InvalidCredentials):
        svc.add_passkey(principal, RP, phone.create(options), name="Late")
    clock.advance(minutes=-6)
    options = svc.passkey_registration_options(principal, RP)
    response = phone.create(options)
    svc.add_passkey(principal, RP, response, name="Phone")
    with pytest.raises(InvalidCredentials):
        svc.add_passkey(principal, RP, response, name="Again")
    assert len(svc.list_passkeys(principal)) == 1


def test_blank_names_are_refused(svc, db, clock):
    _, principal, _ = _signed_in(svc, db, clock)
    phone = VirtualAuthenticator()
    options = svc.passkey_registration_options(principal, RP)
    with pytest.raises(ValidationError):
        svc.add_passkey(principal, RP, phone.create(options), name="  ")


def test_registration_from_another_origin_is_refused(svc, db, clock):
    _, principal, _ = _signed_in(svc, db, clock)
    phone = VirtualAuthenticator(origin="https://stonks.evil")
    options = svc.passkey_registration_options(principal, RP)
    with pytest.raises(InvalidCredentials):
        svc.add_passkey(principal, RP, phone.create(options), name="Phone")


def test_wrong_origin_is_refused_and_counts_as_a_failure(svc, db, clock):
    _, _, phone = _with_passkey(svc, db, clock)
    _, info = _pending(svc)
    options = svc.passkey_options(info, RP)
    # The real phone, but the page that asked was a look-alike site.
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, phone.get(options, origin="https://stonks.evil"))
    with SqliteState(db) as state:
        [row] = state.sql(
            "SELECT COUNT(*) AS n FROM login_attempts WHERE stage = 'mfa' AND success = 0"
        )
    assert row["n"] == 1
    assert '"passkey"' in _audit(db, "auth.mfa.failed")[-1]["details_json"]


def test_assertion_replay_and_cloned_counter_are_refused(svc, db, clock):
    _, _, phone = _with_passkey(svc, db, clock)
    _, info = _pending(svc)
    options = svc.passkey_options(info, RP)
    answer = phone.get(options)
    replay = copy.deepcopy(answer)
    assert svc.verify_passkey(info, RP, answer).session is not None
    # The same answer on a new sign-in: the challenge differs.
    _, info = _pending(svc)
    svc.passkey_options(info, RP)
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, replay)
    # A clone whose counter went backwards.
    _, info = _pending(svc)
    options = svc.passkey_options(info, RP)
    phone.credentials[0].sign_count = 0
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, phone.get(options))


def test_the_challenge_cannot_be_used_twice(svc, db, clock):
    _, _, phone = _with_passkey(svc, db, clock)
    _, info = _pending(svc)
    options = svc.passkey_options(info, RP)
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, phone.get(options, origin="https://stonks.evil"))
    # The failed try spent the challenge: a good answer to it is refused too.
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, phone.get(options))


def test_another_users_passkey_is_refused(svc, db, clock):
    _with_passkey(svc, db, clock, "alice@example.com")
    _, _, bobs_phone = _with_passkey(svc, db, clock, "bob@example.com")
    _, info = _pending(svc, "alice@example.com")
    options = svc.passkey_options(info, RP)
    with pytest.raises(InvalidCredentials):
        svc.verify_passkey(info, RP, bobs_phone.get(options, credential=bobs_phone.credentials[0]))


def test_no_passkey_means_no_options(svc, db, clock):
    _signed_in(svc, db, clock)
    login, info = _pending(svc)
    assert login.passkey is False
    with pytest.raises(ConflictError):
        svc.passkey_options(info, RP)


def test_passkey_refreshes_the_step_up_window(svc, db, clock):
    _, principal, phone = _with_passkey(svc, db, clock)
    clock.advance(minutes=11)
    assert principal.credential_id
    info = _session_info(db, principal.credential_id)
    options = svc.passkey_options(info, RP)
    result = svc.verify_passkey(info, RP, phone.get(options))
    assert result.session is None  # the same session, fresh again
    with SqliteState(db) as state:
        [row] = state.sql(
            "SELECT mfa_verified_at FROM sessions WHERE id_hash = ?", [principal.credential_id]
        )
    assert row["mfa_verified_at"] == clock().isoformat(timespec="seconds")


def _as_session(user_id: str, role: Role, credential_id: str | None) -> Principal:
    return Principal.create(
        user_id=user_id,
        kind="human",
        role=role,
        scopes=session_principal(user_id, role).scopes,
        mfa_fresh=True,
        via="session",
        credential_id=credential_id,
    )


def test_lost_phone_recovery_and_removal(svc, db, clock):
    _, principal, codes = _signed_in(svc, db, clock)
    phone = VirtualAuthenticator()
    options = svc.passkey_registration_options(principal, RP)
    svc.add_passkey(principal, RP, phone.create(options), name="Phone")
    # The phone is lost: a recovery code still signs in.
    _, info = _pending(svc)
    result = svc.verify_mfa(info, recovery_code=codes[0])
    assert result.session is not None
    fresh = svc.principal_for_session(result.session.token, unsafe=False)
    [key] = svc.list_passkeys(fresh)
    stranger = _as_session(DEFAULT_OWNER_ID, Role.ADMIN, fresh.credential_id)
    with pytest.raises(NotFoundError):
        svc.remove_passkey(stranger, key.id)
    clock.advance(minutes=11)
    stale = svc.principal_for_session(result.session.token, unsafe=False)
    with pytest.raises(StepUpRequired):
        svc.remove_passkey(stale, key.id)
    svc.remove_passkey(fresh, key.id)
    assert svc.list_passkeys(fresh) == []
    assert _audit(db, "auth.passkey.remove")
    login, _ = _pending(svc)
    assert login.passkey is False


def test_admin_second_factor_reset_removes_passkeys(svc, db, clock):
    uid, _, _ = _with_passkey(svc, db, clock)
    admin = session_principal(DEFAULT_OWNER_ID, Role.ADMIN)
    svc.reset_mfa(admin, uid)
    with SqliteState(db) as state:
        assert state.sql("SELECT COUNT(*) AS n FROM passkeys")[0]["n"] == 0


def test_passkeys_can_be_switched_off(db, clock):
    svc = make_service(db, clock=clock)
    _with_passkey(svc, db, clock)
    svc.settings = svc.settings.model_copy(update={"passkeys_enabled": False})
    login, info = _pending(svc)
    assert login.passkey is False
    with pytest.raises(ConflictError):
        svc.passkey_options(info, RP)
