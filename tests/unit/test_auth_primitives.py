"""Auth building blocks: password hashing, TOTP, recovery codes, token
format, principals and the policy table. Pure, no database."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from argon2.exceptions import VerifyMismatchError

from stonks.accounts import Role, Scope
from stonks.auth.credentials import hash_secret, mint_api_token, parse_api_token
from stonks.auth.errors import PermissionDenied, StepUpRequired
from stonks.auth.passwords import PasswordHasher, PasswordPolicyError
from stonks.auth.policy import Permission, allowed, require
from stonks.auth.principal import ROLE_SCOPES, ApiScope, Principal
from stonks.auth.recovery import generate_codes, hash_code
from stonks.auth.totp import Totp

FAST = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)


# ---- passwords -------------------------------------------------------------


def test_password_round_trip_uses_argon2id():
    stored = FAST.hash("correct horse battery")
    assert stored.startswith("$argon2id$")
    assert FAST.verify(stored, "correct horse battery")
    assert not FAST.verify(stored, "wrong horse battery")


def test_password_verify_is_false_for_missing_or_garbage_hash():
    assert not FAST.verify(None, "correct horse battery")
    assert not FAST.verify("not-a-hash", "correct horse battery")


@pytest.mark.parametrize("bad", ["short", "x" * 11, "x" * 257, "   " * 5])
def test_password_policy(bad):
    with pytest.raises(PasswordPolicyError):
        FAST.hash(bad)


def test_needs_rehash_when_parameters_change():
    stored = FAST.hash("correct horse battery")
    stronger = PasswordHasher(time_cost=2, memory_cost=8, parallelism=1)
    assert stronger.needs_rehash(stored)
    assert not FAST.needs_rehash(stored)


def test_the_server_hashes_with_the_auth_settings_costs():
    """REQ-ACCT-OPS-3: ``[auth] password_*`` set the argon2id cost, and a
    hash made with the library's lighter defaults is rehashed at sign-in."""
    from stonks.auth.settings import AuthSettings
    from stonks.config import load_settings

    shipped = load_settings().auth
    assert (
        shipped.password_time_cost,
        shipped.password_memory_kib,
        shipped.password_parallelism,
    ) == (8, 65536, 1)
    cheap = AuthSettings(password_time_cost=2, password_memory_kib=8192, password_parallelism=1)
    hasher = PasswordHasher.from_settings(cheap)
    stored = hasher.hash("correct horse battery")
    assert "$m=8192,t=2,p=1$" in stored
    assert hasher.verify(stored, "correct horse battery")
    assert PasswordHasher.from_settings(
        cheap.model_copy(update={"password_time_cost": 3})
    ).needs_rehash(stored)


def _passes(monkeypatch, run) -> int:
    """The argon2 passes ``run`` spends: the time cost of every hash and
    of every check (which costs what the stored hash was made with)."""
    from argon2 import PasswordHasher as Argon2
    from argon2 import extract_parameters

    spent: list[int] = []
    real_hash, real_verify = Argon2.hash, Argon2.verify

    def hashed(self, password, **kw):
        spent.append(self.time_cost)
        return real_hash(self, password, **kw)

    def verified(self, stored, password):
        spent.append(extract_parameters(stored).time_cost)
        return real_verify(self, stored, password)

    with monkeypatch.context() as m:
        m.setattr(Argon2, "hash", hashed)
        m.setattr(Argon2, "verify", verified)
        run()
    return sum(spent)


def test_building_a_hasher_costs_nothing(monkeypatch):
    assert _passes(monkeypatch, lambda: PasswordHasher(time_cost=2, memory_cost=8)) == 0


def test_a_wrong_password_costs_the_same_before_and_after_the_cost_was_raised(monkeypatch):
    """A hash checks at the cost it was made with, so without the rest an
    account that has not signed in since the raise would answer faster than
    a missing one and tell that it exists."""
    old = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1).hash("correct horse battery")
    now = PasswordHasher(time_cost=5, memory_cost=8, parallelism=1)
    new = now.hash("correct horse battery")
    wrong = "wrong horse battery"
    missing = _passes(monkeypatch, lambda: now.check(None, wrong))
    assert missing == 5
    assert _passes(monkeypatch, lambda: now.check(old, wrong)) == missing
    assert _passes(monkeypatch, lambda: now.check(new, wrong)) == missing
    # a password that Unicode normalization changes is checked in both forms
    raw = "wr\uff4fng horse battery"
    assert _passes(monkeypatch, lambda: now.check(None, raw)) == 10
    assert _passes(monkeypatch, lambda: now.check(old, raw)) == 10
    assert now.check(old, "correct horse battery") == "ok"


def test_a_wrong_password_takes_the_same_time_when_the_lanes_or_memory_changed(monkeypatch):
    """Passes over other memory or lanes do not compare, so the time the old
    hash took is what counts. The clock here moves only while argon2 works."""
    from argon2 import PasswordHasher as Argon2
    from argon2 import extract_parameters

    clock = [0.0]

    def work(time_cost: int, memory: int, lanes: int) -> None:
        clock[0] += time_cost * memory / (1.0 if lanes == 1 else 2.4)

    old = PasswordHasher(time_cost=3, memory_cost=8192, parallelism=4).hash("correct horse battery")
    now = PasswordHasher(time_cost=8, memory_cost=8192, parallelism=1)

    def hashed(self, password, **kw):
        work(self.time_cost, self.memory_cost, self.parallelism)
        return "hash"

    def verified(self, stored, password):
        made = extract_parameters(stored)
        work(made.time_cost, made.memory_cost, made.parallelism)
        raise VerifyMismatchError

    def seconds(stored: str | None) -> float:
        clock[0] = 0.0
        assert now.check(stored, "wrong horse battery") is None
        return clock[0]

    monkeypatch.setattr("stonks.auth.passwords.perf_counter", lambda: clock[0])
    monkeypatch.setattr(Argon2, "hash", hashed)
    monkeypatch.setattr(Argon2, "verify", verified)
    missing = seconds(None)
    assert missing == 8 * 8192
    assert seconds(old) == pytest.approx(missing, rel=0.001)


# ---- TOTP ------------------------------------------------------------------

NOW = datetime(2026, 9, 26, 12, 0, 0, tzinfo=UTC)


def test_totp_accepts_current_code_and_returns_its_step():
    totp = Totp()
    secret = totp.new_secret()
    code = pyotp.TOTP(secret).at(NOW)
    step = totp.verify(secret, code, last_step=None, at=NOW)
    assert step == pyotp.TOTP(secret).timecode(NOW)


def test_totp_allows_one_step_of_clock_drift_only():
    totp = Totp()
    secret = totp.new_secret()
    prev = pyotp.TOTP(secret).at(NOW - timedelta(seconds=30))
    old = pyotp.TOTP(secret).at(NOW - timedelta(seconds=90))
    assert totp.verify(secret, prev, last_step=None, at=NOW) is not None
    assert totp.verify(secret, old, last_step=None, at=NOW) is None


def test_totp_rejects_replay_of_a_used_step():
    totp = Totp()
    secret = totp.new_secret()
    code = pyotp.TOTP(secret).at(NOW)
    step = totp.verify(secret, code, last_step=None, at=NOW)
    assert totp.verify(secret, code, last_step=step, at=NOW) is None


@pytest.mark.parametrize("junk", ["", "12345", "abcdef", "1234567"])
def test_totp_rejects_malformed_codes(junk):
    totp = Totp()
    assert totp.verify(totp.new_secret(), junk, last_step=None, at=NOW) is None


def test_totp_provisioning_uri_names_issuer_and_account():
    totp = Totp(issuer="Stonks")
    uri = totp.provisioning_uri("JBSWY3DPEHPK3PXP", "alice@example.com")
    assert uri.startswith("otpauth://totp/")
    assert "issuer=Stonks" in uri and "alice%40example.com" in uri


# ---- recovery codes and token format -----------------------------------------


def test_recovery_codes_are_ten_distinct_80_bit_codes():
    codes = generate_codes()
    assert len(codes) == 10 and len(set(codes)) == 10
    assert all(len(c.replace("-", "")) == 16 for c in codes)


def test_recovery_code_hash_ignores_case_dashes_and_spaces():
    code = generate_codes(1)[0]
    assert hash_code(code) == hash_code(" " + code.upper().replace("-", " ") + " ")
    assert hash_code(code) != hash_code(generate_codes(1)[0])


def test_api_token_format_and_parse():
    token_id, token = mint_api_token()
    assert token.startswith(f"stk_{token_id}_")
    assert parse_api_token(token) == token_id
    assert parse_api_token("stk_nope") is None
    assert parse_api_token("legacy-token") is None
    assert hash_secret(token) != token and len(hash_secret(token)) == 64


# ---- principal and policy ----------------------------------------------------


def _principal(role: Role, scopes=None, *, via="session", mfa_fresh=False) -> Principal:
    return Principal(
        user_id="usr_a",
        kind="human",
        role=role,
        scopes=frozenset(ROLE_SCOPES[role] if scopes is None else scopes),
        mfa_fresh=mfa_fresh,
        via=via,
    )


def test_role_scopes_never_exceed_the_role():
    # Every role paper trades (open sign-up, REQ-ACCT-SIGNUP-17).
    assert ROLE_SCOPES[Role.VIEWER] == {ApiScope.READ, ApiScope.PAPER}
    assert ROLE_SCOPES[Role.TRADER] == {
        ApiScope.READ,
        ApiScope.PAPER,
        ApiScope.TRADE,
        ApiScope.LAB,
    }
    # ``stop`` is the deputy's browser session and nobody's token.
    assert ROLE_SCOPES[Role.ADMIN] == set(ApiScope) - {ApiScope.STOP}
    assert ROLE_SCOPES[Role.DEPUTY] == {ApiScope.READ, ApiScope.STOP}


def test_principal_actor_and_data_scope():
    p = _principal(Role.TRADER)
    assert p.actor == "user:usr_a"
    assert p.scope == Scope(user_id="usr_a", role=Role.TRADER)
    svc = Principal.service("scheduler")
    assert svc.actor == "service:scheduler" and svc.scope.is_service


def test_principal_clamps_scopes_to_role():
    p = Principal.create(
        user_id="usr_a",
        kind="human",
        role=Role.VIEWER,
        scopes={ApiScope.READ, ApiScope.ADMIN},
        mfa_fresh=False,
        via="token",
    )
    assert p.scopes == frozenset({ApiScope.READ})


def test_policy_by_role():
    assert allowed(_principal(Role.VIEWER), Permission.READ)
    assert not allowed(_principal(Role.VIEWER), Permission.PORTFOLIO_TRADE)
    assert allowed(_principal(Role.TRADER), Permission.PORTFOLIO_TRADE)
    assert not allowed(_principal(Role.TRADER), Permission.USERS_MANAGE)
    with pytest.raises(PermissionDenied):
        require(_principal(Role.TRADER), Permission.USERS_MANAGE)


def test_traders_go_live_alone():
    """Owner S10: on trial, approval and the one-order override are each
    trader's own. Approval and the override ask a fresh second factor."""
    trader, viewer = _principal(Role.TRADER, mfa_fresh=True), _principal(Role.VIEWER)
    for permission in (
        Permission.STRATEGY_TRIAL,
        Permission.STRATEGY_PROMOTE,
        Permission.STRATEGY_GO_LIVE,
        Permission.RISK_OVERRIDE,
    ):
        assert allowed(trader, permission)
        assert not allowed(viewer, permission)
    for permission in (Permission.STRATEGY_GO_LIVE, Permission.RISK_OVERRIDE):
        with pytest.raises(StepUpRequired):
            require(_principal(Role.TRADER), permission)
        with pytest.raises(PermissionDenied):
            require(_principal(Role.ADMIN, via="token", mfa_fresh=True), permission)


def test_install_wide_powers_stay_with_admins():
    trader = _principal(Role.TRADER, mfa_fresh=True)
    for permission in (
        Permission.UNIVERSE_ADMIN,
        Permission.OPERATIONS_RUN,
        Permission.USERS_MANAGE,
    ):
        assert not allowed(trader, permission)
        assert allowed(_principal(Role.ADMIN, mfa_fresh=True), permission)


def test_policy_by_token_scope():
    read_only = _principal(Role.ADMIN, {ApiScope.READ}, via="token")
    assert allowed(read_only, Permission.READ)
    assert not allowed(read_only, Permission.LAB_RUN)
    assert not allowed(read_only, Permission.USERS_MANAGE)


def test_step_up_needs_a_fresh_second_factor_on_a_session():
    stale = _principal(Role.ADMIN)
    with pytest.raises(StepUpRequired):
        require(stale, Permission.USERS_MANAGE)
    require(_principal(Role.ADMIN, mfa_fresh=True), Permission.USERS_MANAGE)


def test_tokens_can_never_do_step_up_or_session_only_actions():
    token = _principal(Role.ADMIN, via="token", mfa_fresh=True)
    with pytest.raises(StepUpRequired):
        require(token, Permission.USERS_MANAGE)
    with pytest.raises(PermissionDenied):
        require(token, Permission.TOKENS_MANAGE)


def test_the_lab_worker_scope_is_admin_only_and_confined():
    """A remote lab worker's token (roadmap 14.9): only admins hold the
    scope, it grants only the worker permission, and a token holding only
    it is confined to the worker routes."""
    assert ApiScope.LAB_WORKER not in ROLE_SCOPES[Role.TRADER]
    worker = _principal(Role.ADMIN, {ApiScope.LAB_WORKER}, via="token")
    assert worker.confined and worker.can_write
    assert allowed(worker, Permission.LAB_WORKER)
    assert not allowed(worker, Permission.READ)
    assert not allowed(worker, Permission.LAB_RUN)
    assert not allowed(_principal(Role.TRADER, via="token"), Permission.LAB_WORKER)
    assert not allowed(_principal(Role.ADMIN, {ApiScope.LAB}, via="token"), Permission.LAB_WORKER)
    mixed = _principal(Role.ADMIN, {ApiScope.LAB_WORKER, ApiScope.READ}, via="token")
    assert not mixed.confined
    # a token the role clamped to nothing reaches nothing, not even reads
    assert _principal(Role.ADMIN, set(), via="token").confined


def test_every_permission_has_a_rule():
    from stonks.auth.policy import POLICY

    assert set(POLICY) == set(Permission)


def test_the_status_probe_scope_is_admin_only_confined_and_read_only():
    """The public status page's token reads the component health and nothing else."""
    assert ApiScope.STATUS_PROBE not in ROLE_SCOPES[Role.TRADER]
    probe = _principal(Role.ADMIN, {ApiScope.STATUS_PROBE}, via="token")
    assert probe.confined and not probe.can_write
    assert allowed(probe, Permission.STATUS_READ)
    assert not allowed(probe, Permission.READ)
    assert allowed(_principal(Role.ADMIN, via="token"), Permission.STATUS_READ)
    assert not allowed(_principal(Role.TRADER, via="token"), Permission.STATUS_READ)
    assert not allowed(_principal(Role.VIEWER), Permission.STATUS_READ)


# ---- error codes (REQ-ACCT-UX-7) --------------------------------------------


def test_every_auth_error_has_its_own_stable_code():
    """The console maps the code to a sentence, so none may fall back to the
    base class or share a code with another."""
    from stonks.app.errors import ConfigurationError
    from stonks.auth import errors

    def subclasses(cls: type) -> set[type]:
        return {cls}.union(*(subclasses(c) for c in cls.__subclasses__()))

    # AccountNotReady carries one of two codes per instance.
    base = {errors.AuthError, errors.AccountNotReady}
    found = {c for c in subclasses(errors.AuthError) - base if c.__module__ == errors.__name__}
    codes = {c.__name__: vars(c).get("code") for c in found}
    assert all(codes.values()), codes
    assert len(set(codes.values())) == len(codes), codes
    assert {"mfa_required", "step_up_required", "too_many_attempts", "csrf_failed"} <= set(
        codes.values()
    )
    assert errors.AuthNotConfigured.code == ConfigurationError.code == "not_configured"
    wait = errors.TooManyAttempts(290)
    assert wait.headers == {"Retry-After": "290"}
