"""Login, second factor, sessions, API tokens and user administration.

Transport-neutral: the REST layer turns results into cookies and JSON, the
CLI (``python -m stonks.auth``) calls the bootstrap helpers. Every step that
matters is written to ``audit_log`` in the same transaction as the change.

Flow for a browser:

1. ``login`` checks the password and opens a *pending* session (no second
   factor yet). A pending session can only enrol or verify the second factor.
2. First login: ``enrol_start`` + ``enrol_confirm`` (TOTP is mandatory for
   every human, decision 2026-09-26). Later logins: ``verify_mfa`` with a
   TOTP code or a recovery code.
   A passkey or phone biometrics (WebAuthn) works as the second factor
   too once the person added one from a signed-in session
   (``passkey_options`` + ``verify_passkey``).
3. The pending session is replaced by a fresh one (new id and CSRF token),
   so an id seen before the second factor is worth nothing afterwards.

Scripts and MCP use per-user API tokens (``stk_<id>_<secret>``) created
from a signed-in session. ``STONKS_API_TOKEN`` keeps working as a token of
the bootstrap admin, with a deprecation warning.
"""

from __future__ import annotations

import hmac
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from stonks.accounts import (
    DEFAULT_OWNER_ID,
    AuditLog,
    NotFound,
    Role,
    Scope,
    User,
    UserRepository,
    sign_in_gate,
)
from stonks.accounts.access_requests import AccessRequest, AccessRequests, settle_granted
from stonks.accounts.consents import ConsentService, ConsentStatus
from stonks.accounts.credential import Credential
from stonks.accounts.deletion import AccountDeletion
from stonks.accounts.models import UiLanguage, stored_role
from stonks.accounts.users import normalize_email
from stonks.app.errors import ConflictError, FieldError, NotFoundError, ValidationError
from stonks.auth import lockout
from stonks.auth.client_key import rate_key
from stonks.auth.credentials import (
    hash_secret,
    looks_like_api_token,
    mint_api_token,
    parse_api_token,
    random_secret,
)
from stonks.auth.errors import (
    AccountNotReady,
    AuthNotConfigured,
    CsrfFailed,
    InvalidCredentials,
    MfaLocked,
    MfaRequired,
    NotAuthenticated,
    PermissionDenied,
    SecondFactorNeeded,
    StateBusy,
    StepUpRequired,
    TooManyAttempts,
)
from stonks.auth.mfa_recovery import RecoveryRequests
from stonks.auth.notices import (
    NEW_DEVICE_DAYS,
    SecurityNotice,
    SecurityNotifier,
    describe_device,
    describe_place,
)
from stonks.auth.passkeys import (
    CEREMONY_SECONDS,
    KnownPasskey,
    PasskeyError,
    PasskeyFactor,
    RelyingParty,
    WebAuthnPasskeys,
)
from stonks.auth.passwords import PasswordHasher, PasswordPolicy, PasswordPolicyError
from stonks.auth.policy import Permission, require
from stonks.auth.principal import ROLE_SCOPES, ApiScope, Principal
from stonks.auth.recovery import generate_codes, hash_code
from stonks.auth.settings import AuthSettings
from stonks.auth.token_uses import TokenUse, last_uses, record_use
from stonks.auth.totp import Totp
from stonks.core.zones import known_zone
from stonks.logging import get_logger
from stonks.security import SecretBox, SecretBoxError
from stonks.store.state import SqliteState

_log = get_logger("stonks.auth")

StateFactory = Callable[[], AbstractContextManager[SqliteState]]
Clock = Callable[[], datetime]
NextStep = Literal["enrol", "verify"]
MfaMethod = Literal["totp", "recovery_code", "passkey"]
_PASSKEY_NAME_MAX = 60

#: ``last_seen_at`` / ``last_used_at`` are refreshed at most this often.
_TOUCH_EVERY = timedelta(seconds=60)


#: The longest a personal API token lasts, and its default (REQ-ACCT-TOK-8).
TOKEN_MAX_DAYS = 365

#: A working token unused this long is flagged to its owner and the admins
#: (REQ-ACCT-TOK-9).
TOKEN_STALE_DAYS = 90

#: Days before expiry the owner is told (the ``api_housekeeping`` job).
TOKEN_NOTICE_DAYS = 7


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _parse(ts: str | None) -> datetime | None:
    return datetime.fromisoformat(ts) if ts else None


def totp_aad(user_id: str) -> str:
    """Binds a sealed second-factor secret to its person (the re-wrap in
    :mod:`stonks.security.rewrap` uses it too)."""
    return f"users.totp_secret:{user_id}"


def _installed_version() -> str:
    from stonks import __version__

    return __version__


def _release(version: str) -> tuple[int, ...]:
    """``"1.2.3"`` as ``(1, 2, 3)``. A suffix such as ``rc1`` is ignored."""
    parts: list[int] = []
    for piece in version.split("."):
        digits = re.match(r"\d+", piece)
        parts.append(int(digits.group()) if digits else 0)
    return tuple(parts)


def _is_lock_error(exc: sqlite3.OperationalError) -> bool:
    text = str(exc).lower()
    return "locked" in text or "busy" in text


# ---- results ---------------------------------------------------------------


@dataclass(frozen=True)
class SessionInfo:
    id_hash: str
    user: User
    created_at: datetime
    mfa_verified_at: datetime | None

    @property
    def pending(self) -> bool:
        return self.mfa_verified_at is None


@dataclass(frozen=True)
class NewSession:
    """Secrets for the cookies; shown once, stored only as hashes."""

    token: str
    csrf_token: str
    expires_at: datetime


@dataclass(frozen=True)
class LoginResult:
    session: NewSession
    user: User
    next_step: NextStep
    #: The person has a passkey that can finish this sign-in.
    passkey: bool = False
    #: The day this account will be deleted (REQ-ACCT-REG-9), when its owner
    #: asked for it. Finishing the sign-in keeps the account, so the sign-in
    #: page asks first (REQ-UX-STATE-5).
    deletion_due_at: str | None = None


@dataclass(frozen=True)
class EnrolStart:
    secret: str
    otpauth_uri: str


@dataclass(frozen=True)
class MfaResult:
    #: Set when the pending session was replaced by a full one.
    session: NewSession | None
    #: Set on enrolment (the first ten codes) only.
    recovery_codes: list[str] | None
    method: MfaMethod
    recovery_codes_left: int


@dataclass(frozen=True)
class PasskeyInfo:
    """A passkey as its owner sees it (no key material)."""

    id: str
    name: str
    backed_up: bool
    created_at: str
    last_used_at: str | None

    @classmethod
    def from_row(cls, row: Any) -> PasskeyInfo:
        return cls(
            id=row["id"],
            name=row["name"],
            backed_up=bool(row["backed_up"]),
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
        )


@dataclass(frozen=True)
class ApiTokenInfo:
    id: str
    user_id: str
    name: str
    scopes: tuple[ApiScope, ...]
    created_at: str
    last_used_at: str | None
    expires_at: str | None
    revoked_at: str | None
    #: MCP tool groups the token may use (roadmap 23.8); None means every group.
    toolsets: tuple[str, ...] | None = None
    #: Still works and was not used for :data:`TOKEN_STALE_DAYS` days.
    stale: bool = False

    @classmethod
    def from_row(cls, row: Any, *, now: datetime | None = None) -> ApiTokenInfo:
        return cls(
            id=row["id"],
            user_id=row["user_id"],
            name=row["name"],
            scopes=tuple(ApiScope(s) for s in json.loads(row["scopes"])),
            created_at=row["created_at"],
            last_used_at=row["last_used_at"],
            expires_at=row["expires_at"],
            revoked_at=row["revoked_at"],
            toolsets=_toolsets(row["toolsets"]),
            stale=now is not None and _stale_token(row, now),
        )


@dataclass(frozen=True)
class SessionListing:
    """One signed-in session of the caller (REQ-UX-SEC-3). ``id`` is a
    hash of the stored hash: it names the row and opens nothing."""

    id: str
    created_at: str
    last_seen_at: str
    expires_at: str
    ip: str | None
    device: str
    place: str
    current: bool


@dataclass(frozen=True)
class AccessEnded:
    """What :meth:`AuthService.end_other_access` ended."""

    api_tokens: int
    telegram: bool


def session_public_id(id_hash: str) -> str:
    return hash_secret(f"session:{id_hash}")[:24]


@dataclass(frozen=True)
class UserAuthInfo:
    """A user plus second-factor status (no secrets, no holdings)."""

    user: User
    mfa_enrolled: bool
    #: Passkeys the person added (sign-in and step-up with them).
    passkeys: int = 0
    #: The newest use of any of the person's API tokens.
    last_token_used_at: str | None = None
    #: No sign-in and no token use for ``dormant_days``.
    dormant: bool = False
    #: Too many wrong codes in a row: no code works until an admin resets.
    mfa_locked: bool = False
    #: Working API tokens nobody used for :data:`TOKEN_STALE_DAYS` days.
    stale_tokens: int = 0
    #: Added by an admin and no password chosen yet: an invite waits.
    invited: bool = False
    #: Where the sign-up came from in words (``Tailscale``, ``Internet``),
    #: from the IP on its ``signup.created`` audit row (sign-ups list only).
    signup_place: str | None = None
    #: The ISO 3166-1 alpha-2 country of that IP, when a geo-IP file is set
    #: (``[accounts] geoip_country_file``) and covers it (REQ-ACCT-REG-14).
    signup_country: str | None = None
    #: The person's last request for trader access (only :meth:`AuthService.me`).
    access_request: AccessRequest | None = None


class AuthService:
    def __init__(
        self,
        state_factory: StateFactory,
        *,
        settings: AuthSettings | None = None,
        hasher: PasswordHasher | None = None,
        totp: Totp | None = None,
        box: SecretBox | None = None,
        legacy_token: Callable[[], str | None] = lambda: None,
        clock: Clock | None = None,
        policy: PasswordPolicy | None = None,
        consent_versions: Callable[[], Mapping[str, int]] | None = None,
        notifier: SecurityNotifier | None = None,
        passkeys: PasskeyFactor | None = None,
        version: Callable[[], str] | None = None,
    ) -> None:
        self._state_factory = state_factory
        #: The running Stonks version: the shared token stops after
        #: ``legacy_token_last_version`` (REQ-ACCT-TOK-10).
        self._version = version or _installed_version
        self.settings = settings or AuthSettings()
        self._hasher = hasher or PasswordHasher.from_settings(self.settings)
        self._policy = policy
        #: Current versions of the legal documents (``[accounts.signup]``);
        #: none: no consent is asked (tests, the shell).
        self._consent_versions = consent_versions or dict
        self._totp = totp or Totp(issuer=self.settings.totp_issuer)
        self._passkeys = passkeys or WebAuthnPasskeys()
        self._box = box
        self._legacy_token = legacy_token
        self._clock = clock or (lambda: datetime.now(UTC))
        self._legacy_warned = False
        #: Sign-in and credential-change notices (REQ-ACCT-AUTH-15); none:
        #: nothing is sent (tests, the shell without a router).
        self._notifier = notifier

    # ---- plumbing ------------------------------------------------------------

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        """A state connection. A write lock held past the busy timeout is
        :class:`StateBusy` (503 with ``Retry-After``), so a sign-in never
        hangs and never fails with a raw database error (REQ-ACCT-OPS-5)."""
        try:
            with self._state_factory() as state:
                yield state
        except sqlite3.OperationalError as exc:
            if not _is_lock_error(exc):
                raise
            _log.warning("auth.state_busy", error=str(exc)[:120])
            raise StateBusy() from None

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def _secret_box(self) -> SecretBox:
        if self._box is None:
            try:
                self._box = SecretBox.from_env()
            except SecretBoxError:
                raise AuthNotConfigured(
                    "second-factor secrets need an encryption key; set STONKS_SECRET_KEYS"
                ) from None
        return self._box

    @staticmethod
    def _auth_row(state: SqliteState, user_id: str) -> Any:
        rows = state.sql(
            "SELECT password_hash, totp_secret_enc, mfa_enrolled_at, totp_last_step,"
            " mfa_locked_at, must_change_password, deletion_due_at FROM users WHERE id = ?",
            [user_id],
        )
        if not rows:
            raise NotFound(f"user {user_id!r} not found")
        return rows[0]

    def _notify(self, state: SqliteState, notice: SecurityNotice) -> None:
        """Queue a security notice in the caller's transaction. A failure is
        logged, never raised: the change itself must stand."""
        if self._notifier is None:
            return
        try:
            self._notifier(state, notice)
        except Exception as exc:
            _log.error("auth.notice_failed", kind=notice.kind, error=str(exc))

    # ---- rate limit ------------------------------------------------------------

    def _count_failed_token(self, ip: str) -> None:
        """Record a failed bearer token from ``ip``, or raise
        :class:`TooManyAttempts` when the address has used up the window's
        failures. Same limit and window as a sign-in, but a counter of its
        own: a client left running with a dead token must not lock the
        people behind its address out of signing in."""
        now = self._now()
        with self._state() as state:
            wait = lockout.token_locked_for(state, self.settings, now, ip=ip)
            if wait is not None:
                raise TooManyAttempts(wait)
            state.execute(
                "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                " VALUES (NULL, ?, 'token', 0, ?)",
                [rate_key(ip), _iso(now)],
            )

    def _reserve(
        self, state: SqliteState, email: str, ip: str | None, stage: Literal["password", "mfa"]
    ) -> int:
        """Check the limits and record this attempt as a failure in one
        ``BEGIN IMMEDIATE`` transaction, before the slow check runs. Parallel
        requests are serialized here and each counts the others, so a burst
        never gets more than ``max_failures`` guesses (review finding AS-11).
        A success later flips the row with :meth:`_succeeded`. A refused try
        is no guess: it only leaves where it was refused (the people portal
        reads it)."""
        now = self._now()
        attempt_id = 0
        state.con.execute("BEGIN IMMEDIATE")
        try:
            wait = lockout.locked_for(state, self.settings, now, email=email, ip=ip)
            if wait is not None:
                lockout.record_refusal(state, self.settings, now, email=email, ip=ip)
            else:
                [row] = state.execute(
                    "INSERT INTO login_attempts (email, ip, stage, success, created_at)"
                    " VALUES (?, ?, ?, 0, ?) RETURNING id",
                    [email, rate_key(ip), stage, _iso(now)],
                ).fetchall()
                attempt_id = int(row[0])
        except BaseException:
            state.con.execute("ROLLBACK")
            raise
        state.con.execute("COMMIT")
        if wait is not None:
            raise TooManyAttempts(wait)
        return attempt_id

    @staticmethod
    def _succeeded(state: SqliteState, attempt_id: int) -> None:
        state.execute("UPDATE login_attempts SET success = 1 WHERE id = ?", [attempt_id])

    @staticmethod
    def _release(state: SqliteState, attempt_id: int) -> None:
        """Forget a reserved attempt that never checked a secret (a refused
        request, not a guess)."""
        state.execute("DELETE FROM login_attempts WHERE id = ?", [attempt_id])

    # ---- sessions --------------------------------------------------------------

    def _open_session(
        self,
        state: SqliteState,
        user_id: str,
        *,
        mfa_verified: bool,
        ip: str | None,
        user_agent: str | None,
    ) -> NewSession:
        now = self._now()
        lifetime = (
            timedelta(days=self.settings.session_absolute_days)
            if mfa_verified
            else timedelta(minutes=self.settings.pending_login_minutes)
        )
        token, csrf = random_secret(), random_secret()
        state.execute(
            "INSERT INTO sessions (id_hash, user_id, csrf_hash, created_at, last_seen_at,"
            " expires_at, mfa_verified_at, ip, user_agent) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                hash_secret(token),
                user_id,
                hash_secret(csrf),
                _iso(now),
                _iso(now),
                _iso(now + lifetime),
                _iso(now) if mfa_verified else None,
                ip,
                (user_agent or "")[:256] or None,
            ],
        )
        return NewSession(token=token, csrf_token=csrf, expires_at=now + lifetime)

    def session(self, token: str | None, *, csrf: str | None = None, unsafe: bool) -> SessionInfo:
        """The live session behind a cookie value (pending or full). Unsafe
        methods also need the CSRF header of that session."""
        if not token:
            raise NotAuthenticated()
        now = self._now()
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM sessions WHERE id_hash = ? AND revoked_at IS NULL",
                [hash_secret(token)],
            )
            if not rows:
                raise NotAuthenticated("session expired or signed out")
            row = rows[0]
            last_seen = _parse(row["last_seen_at"]) or now
            idle = timedelta(hours=self.settings.session_idle_hours)
            if now >= (_parse(row["expires_at"]) or now) or now - last_seen >= idle:
                raise NotAuthenticated("session expired or signed out")
            try:
                user = UserRepository(state).get(row["user_id"])
            except NotFound:
                raise NotAuthenticated("session expired or signed out") from None
            if sign_in_gate(user) != "ok":
                raise NotAuthenticated("session expired or signed out")
            if unsafe and not (csrf and hmac.compare_digest(hash_secret(csrf), row["csrf_hash"])):
                raise CsrfFailed("missing or wrong X-CSRF-Token header")
            if now - last_seen >= _TOUCH_EVERY:
                with state.background_writes():  # a lost touch costs nothing
                    state.execute(
                        "UPDATE sessions SET last_seen_at = ? WHERE id_hash = ?",
                        [_iso(now), row["id_hash"]],
                    )
        return SessionInfo(
            id_hash=row["id_hash"],
            user=user,
            created_at=_parse(row["created_at"]) or now,
            mfa_verified_at=_parse(row["mfa_verified_at"]),
        )

    def principal_for_session(
        self, token: str | None, *, csrf: str | None = None, unsafe: bool
    ) -> Principal:
        info = self.session(token, csrf=csrf, unsafe=unsafe)
        if info.pending:
            with self._state() as state:
                enrolled = self._auth_row(state, info.user.id)["mfa_enrolled_at"] is not None
            raise MfaRequired(
                "finish signing in with your second factor",
                next_step="verify" if enrolled else "enrol",
            )
        window = timedelta(minutes=self.settings.step_up_minutes)
        fresh = info.mfa_verified_at is not None and self._now() - info.mfa_verified_at < window
        with self._state() as state:
            password_due = bool(self._auth_row(state, info.user.id)["must_change_password"])
        return Principal.create(
            user_id=info.user.id,
            kind=info.user.kind,
            role=info.user.role,
            scopes=ROLE_SCOPES[info.user.role],
            mfa_fresh=fresh,
            via="session",
            credential_id=info.id_hash,
            consent_due=self.consent_due(info.user.id),
            password_due=password_due,
        )

    def consent_due(self, user_id: str) -> list[str]:
        """Legal documents whose current version ``user_id`` has not
        accepted (``[]`` when no versions are configured)."""
        versions = self._consent_versions()
        if not versions:
            return []
        with self._state() as state:
            return ConsentService(state).due(user_id, versions)

    def consent_versions(self) -> dict[str, int]:
        return dict(self._consent_versions())

    def consent_status(self, user_id: str) -> list[ConsentStatus]:
        with self._state() as state:
            return ConsentService(state).status(user_id, self.consent_versions())

    def accept_consents(
        self, principal: Principal, kinds: list[str], *, ip: str | None = None
    ) -> list[str]:
        """Record acceptance of the current version of ``kinds``."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state:
            return ConsentService(state).accept(
                principal.user_id, kinds, self.consent_versions(), actor=principal.actor, ip=ip
            )

    # ---- bearer tokens ---------------------------------------------------------

    def principal_for_bearer(
        self, token: str, *, ip: str | None = None, route_group: str | None = None
    ) -> Principal:
        """The principal of a bearer token. Failed tokens are limited per
        client IP like failed sign-ins (REQ-API-AUTH-19): past the limit a
        wrong token is 429 until the window ends. The token is checked
        first, so a good one always works, also next to a broken client on
        the same address. Tokens are long random values, so that tells a
        guesser nothing. ``route_group`` (the part of the API a request is
        for) adds the request to the token's use log."""
        try:
            if looks_like_api_token(token):
                return self._principal_for_api_token(token, ip=ip, route_group=route_group)
            return self._principal_for_legacy(token)
        except NotAuthenticated:
            if ip:
                self._count_failed_token(ip)
            raise

    def _principal_for_api_token(
        self, token: str, *, ip: str | None, route_group: str | None
    ) -> Principal:
        token_id = parse_api_token(token)
        if token_id is None:
            raise NotAuthenticated()
        now = self._now()
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM api_tokens WHERE id = ? AND revoked_at IS NULL", [token_id]
            )
            if not rows or not hmac.compare_digest(rows[0]["token_hash"], hash_secret(token)):
                raise NotAuthenticated()
            row = rows[0]
            expires = _parse(row["expires_at"])
            if expires is not None and now >= expires:
                self._audit_expiry(state, dict(row))
                raise NotAuthenticated("token expired")
            user = UserRepository(state).get(row["user_id"])
            if user.status != "active" or user.deleted:
                raise NotAuthenticated()
            # A person's token obeys the same gate as their sign-in: an
            # account sent back to waiting keeps no way in (review L5).
            if user.kind == "human" and sign_in_gate(user) != "ok":
                raise NotAuthenticated()
            last_used = _parse(row["last_used_at"])
            if last_used is None or now - last_used >= _TOUCH_EVERY:
                state.execute(
                    "UPDATE api_tokens SET last_used_at = ? WHERE id = ?", [_iso(now), token_id]
                )
            if last_used is None or last_used.date() != now.date():
                # One row per token and day says the token is in use. Each
                # write it makes has its own row (REQ-QUAL-SEC-19).
                AuditLog(state).record(
                    Scope(user_id=user.id, role=user.role, kind=user.kind).actor,
                    "auth.token.use",
                    "api_token",
                    token_id,
                    credential=Credential("token", token_id),
                )
            if route_group is not None:
                record_use(
                    state, token_id=token_id, user_id=user.id, now=now, ip=ip, group=route_group
                )
        return Principal.create(
            user_id=user.id,
            kind=user.kind,
            role=user.role,
            scopes=json.loads(row["scopes"]),
            mfa_fresh=False,
            via="token",
            credential_id=token_id,
            toolsets=_toolsets(row["toolsets"]),
            consent_due=self.consent_due(user.id),
        )

    @staticmethod
    def _audit_expiry(state: SqliteState, row: Mapping[str, Any]) -> None:
        """One ``auth.token.expire`` row, the first time an expired token
        is refused (REQ-API-AUTH-19)."""
        seen = state.sql(
            "SELECT 1 FROM audit_log WHERE action = 'auth.token.expire' AND target_id = ?",
            [row["id"]],
        )
        if not seen:
            AuditLog(state).record(
                f"user:{row['user_id']}",
                "auth.token.expire",
                "api_token",
                row["id"],
                details={"name": row["name"], "expired_at": row["expires_at"]},
            )

    def legacy_token_accepted(self) -> bool:
        """True while this version still accepts the shared
        ``STONKS_API_TOKEN`` (owner decision ACCT3, REQ-ACCT-TOK-10)."""
        last = self.settings.legacy_token_last_version
        return _release(self._version()) <= _release(last)

    def _principal_for_legacy(self, token: str) -> Principal:
        if not self.legacy_token_accepted():
            raise NotAuthenticated(
                "the shared STONKS_API_TOKEN stopped working after version "
                f"{self.settings.legacy_token_last_version}. Use a personal API token (stk_...)"
            )
        configured = self._legacy_token()
        if not configured:
            raise AuthNotConfigured("API token not configured; set STONKS_API_TOKEN")
        if not hmac.compare_digest(token.encode("utf-8"), configured.encode("utf-8")):
            raise NotAuthenticated()
        if not self._legacy_warned:
            self._legacy_warned = True
            _log.warning(
                "auth.legacy_token_used",
                detail="STONKS_API_TOKEN acts as the bootstrap admin; "
                "switch to a personal token (stk_...) before it is removed",
            )
        with self._state() as state:
            try:
                user = UserRepository(state).get(DEFAULT_OWNER_ID)
            except NotFound:
                user = None
        if user is None or user.status != "active":
            raise AuthNotConfigured(
                "the bootstrap admin is missing or disabled; run `stonks db init`"
            )
        return Principal.create(
            user_id=user.id,
            kind=user.kind,
            role=user.role,
            scopes=ROLE_SCOPES[user.role],
            mfa_fresh=False,
            via="legacy",
        )

    # ---- login and logout ------------------------------------------------------

    def login(
        self, email: str, password: str, *, ip: str | None = None, user_agent: str | None = None
    ) -> LoginResult:
        key = normalize_email(email or "")
        with self._state() as state:
            attempt = self._reserve(state, key, ip, "password")
            try:
                user = UserRepository(state).get_by_email(key) if key else None
            except NotFound:
                user = None
            stored = self._auth_row(state, user.id)["password_hash"] if user else None
            match = self._hasher.check(stored, password or "")
            gate = sign_in_gate(user) if user is not None else "refused"
            if match is None or user is None or gate == "refused":
                if user is not None:
                    AuditLog(state).record(
                        f"user:{user.id}", "auth.login_failed", "user", user.id, ip=ip
                    )
                raise InvalidCredentials("wrong email or password")
            if gate != "ok":
                # A correct password: not a guess, so it never counts
                # toward the lock. The answer is shown only now.
                code = "email_unverified" if gate == "verify_email" else "awaiting_approval"
                with state.transaction():
                    self._succeeded(state, attempt)
                    AuditLog(state).record(
                        f"user:{user.id}",
                        "auth.login.not_ready",
                        "user",
                        user.id,
                        details={"reason": code},
                        ip=ip,
                    )
                raise AccountNotReady(code)
            self._apply_due_recovery(state, user.id, ip=ip)
            row = self._auth_row(state, user.id)
            enrolled = row["mfa_enrolled_at"] is not None
            passkey = enrolled and bool(self._known_passkeys(state, user.id))
            # Hashed before the write lock is taken: a hash is slow on
            # purpose, and every other write would wait for it.
            upgraded = (
                self._hasher.hash(password)
                if stored and (match == "legacy" or self._hasher.needs_rehash(stored))
                else None
            )
            with state.transaction():
                self._succeeded(state, attempt)
                if upgraded is not None:
                    # Only over the hash that was checked: a password changed
                    # meanwhile stays.
                    state.execute(
                        "UPDATE users SET password_hash = ? WHERE id = ? AND password_hash = ?",
                        [upgraded, user.id, stored],
                    )
                session = self._open_session(
                    state, user.id, mfa_verified=False, ip=ip, user_agent=user_agent
                )
                AuditLog(state).record(
                    f"user:{user.id}",
                    "auth.login.password",
                    "user",
                    user.id,
                    details={"next": "verify" if enrolled else "enrol"},
                    ip=ip,
                )
        return LoginResult(
            session=session,
            user=user,
            next_step="verify" if enrolled else "enrol",
            passkey=passkey,
            deletion_due_at=row["deletion_due_at"],
        )

    def logout(self, session_hash: str, *, actor: str, ip: str | None = None) -> None:
        with self._state() as state, state.transaction():
            row = state.sql("SELECT user_id FROM sessions WHERE id_hash = ?", [session_hash])
            state.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id_hash = ? AND revoked_at IS NULL",
                [_iso(self._now()), session_hash],
            )
            if row:
                AuditLog(state).record(actor, "auth.logout", "user", row[0]["user_id"], ip=ip)

    def _revoke_all(self, state: SqliteState, user_id: str, *, keep: str | None = None) -> None:
        now = _iso(self._now())
        state.execute(
            "UPDATE sessions SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL"
            " AND id_hash IS NOT ?",
            [now, user_id, keep],
        )

    # ---- the session list (REQ-UX-SEC-3) ---------------------------------------

    def list_sessions(self, principal: Principal) -> list[SessionListing]:
        """The caller's own signed-in sessions, newest activity first:
        full (second factor done), not revoked, not expired."""
        require(principal, Permission.ACCOUNT_SELF)
        now = self._now()
        idle = _iso(now - timedelta(hours=self.settings.session_idle_hours))
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM sessions WHERE user_id = ? AND revoked_at IS NULL"
                " AND mfa_verified_at IS NOT NULL AND expires_at > ? AND last_seen_at > ?"
                " ORDER BY last_seen_at DESC, created_at DESC, id_hash",
                [principal.user_id, _iso(now), idle],
            )
        return [
            SessionListing(
                id=session_public_id(r["id_hash"]),
                created_at=r["created_at"],
                last_seen_at=r["last_seen_at"],
                expires_at=r["expires_at"],
                ip=r["ip"],
                device=describe_device(r["user_agent"]),
                place=describe_place(r["ip"]),
                current=r["id_hash"] == principal.credential_id,
            )
            for r in rows
        ]

    def revoke_session(
        self, principal: Principal, session_id: str, *, ip: str | None = None
    ) -> None:
        """Sign out one of the caller's sessions, with a fresh second factor
        (REQ-ACCT-SESS-8). Another person's session reads as not found."""
        require(principal, Permission.ACCESS_END)
        with self._state() as state, state.transaction():
            rows = state.sql(
                "SELECT id_hash FROM sessions WHERE user_id = ? AND revoked_at IS NULL",
                [principal.user_id],
            )
            match = [r["id_hash"] for r in rows if session_public_id(r["id_hash"]) == session_id]
            if not match:
                raise NotFoundError("session not found")
            state.execute(
                "UPDATE sessions SET revoked_at = ? WHERE id_hash = ?",
                [_iso(self._now()), match[0]],
            )
            AuditLog(state).record(
                principal.actor, "auth.session.revoke", "user", principal.user_id, ip=ip
            )

    def revoke_other_sessions(self, principal: Principal, *, ip: str | None = None) -> int:
        """Sign out every session of the caller but this one, with a fresh
        second factor. Returns how many were signed out."""
        require(principal, Permission.ACCESS_END)
        with self._state() as state, state.transaction():
            [row] = state.sql(
                "SELECT COUNT(*) AS n FROM sessions WHERE user_id = ? AND revoked_at IS NULL"
                " AND id_hash IS NOT ?",
                [principal.user_id, principal.credential_id],
            )
            count = int(row["n"])
            self._revoke_all(state, principal.user_id, keep=principal.credential_id)
            AuditLog(state).record(
                principal.actor,
                "auth.session.revoke_others",
                "user",
                principal.user_id,
                details={"count": count},
                ip=ip,
            )
            if count:
                self._notify(state, SecurityNotice(principal.user_id, "sessions_revoked", ip=ip))
        return count

    def end_other_access(
        self,
        principal: Principal,
        *,
        api_tokens: bool,
        telegram: bool,
        ip: str | None = None,
    ) -> AccessEnded:
        """Revoke every API token of the caller, unlink their Telegram chat,
        or both: what a password change offers (REQ-ACCT-AUTH-11), because
        neither stops with the old password."""
        require(principal, Permission.ACCESS_END)
        if not (api_tokens or telegram):
            raise ValidationError("choose the API tokens, the Telegram link or both")
        user_id = principal.user_id
        with self._state() as state, state.transaction():
            tokens = self._revoke_tokens(state, user_id) if api_tokens else 0
            unlinked = telegram and self._drop_telegram(
                state, user_id, actor=principal.actor, reason="password_change"
            )
            if tokens:
                AuditLog(state).record(
                    principal.actor,
                    "auth.token.revoke_all",
                    "user",
                    user_id,
                    details={"count": tokens},
                    ip=ip,
                )
            if tokens or unlinked:
                self._notify(state, SecurityNotice(user_id, "access_ended", ip=ip))
        return AccessEnded(api_tokens=tokens, telegram=unlinked)

    # ---- second factor -------------------------------------------------------

    def enrol_start(self, info: SessionInfo) -> EnrolStart:
        """A new TOTP secret for the authenticator app. Allowed only while
        no factor is enrolled (an admin reset clears it)."""
        box = self._secret_box()
        with self._state() as state:
            if self._auth_row(state, info.user.id)["mfa_enrolled_at"] is not None:
                raise ConflictError("a second factor is already set up")
            secret = self._totp.new_secret()
            sealed = box.seal(secret.encode(), aad=totp_aad(info.user.id))
            state.execute(
                "UPDATE users SET totp_secret_enc = ?, totp_last_step = NULL WHERE id = ?",
                [sealed.token, info.user.id],
            )
        account = info.user.email or info.user.id
        return EnrolStart(secret=secret, otpauth_uri=self._totp.provisioning_uri(secret, account))

    def enrol_confirm(
        self,
        info: SessionInfo,
        code: str,
        *,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> MfaResult:
        box = self._secret_box()
        key = (info.user.email or info.user.id).lower()
        with self._state() as state:
            attempt = self._reserve(state, key, ip, "mfa")
            row = self._auth_row(state, info.user.id)
            if row["mfa_enrolled_at"] is not None:
                self._release(state, attempt)
                raise ConflictError("a second factor is already set up")
            if row["totp_secret_enc"] is None:
                self._release(state, attempt)
                raise ConflictError("start the set-up first")
            secret = self._open_secret(box, row["totp_secret_enc"], info.user.id)
            step = self._totp.verify(secret, code, last_step=None, at=self._now())
            if step is None:
                raise InvalidCredentials("wrong code")
            codes = generate_codes()
            now = _iso(self._now())
            with state.transaction():
                self._succeeded(state, attempt)
                state.execute(
                    "UPDATE users SET mfa_enrolled_at = ?, totp_last_step = ? WHERE id = ?",
                    [now, step, info.user.id],
                )
                self._store_codes(state, info.user.id, codes)
                session = self._complete(state, info, ip=ip, user_agent=user_agent)
                AuditLog(state).record(
                    f"user:{info.user.id}",
                    "auth.mfa.enrol",
                    "user",
                    info.user.id,
                    details={"factor": "totp"},
                    ip=ip,
                )
                self._notify(
                    state,
                    SecurityNotice(info.user.id, "mfa_enrolled", ip=ip, user_agent=user_agent),
                )
        return MfaResult(
            session=session,
            recovery_codes=codes,
            method="totp",
            recovery_codes_left=len(codes),
        )

    def verify_mfa(
        self,
        info: SessionInfo,
        *,
        code: str | None = None,
        recovery_code: str | None = None,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> MfaResult:
        """Second step of a login, or a step-up on a full session."""
        if bool(code) == bool(recovery_code):
            raise ValidationError("send exactly one of code or recovery_code")
        key = (info.user.email or info.user.id).lower()
        with self._state() as state:
            attempt = self._reserve(state, key, ip, "mfa")
            row = self._auth_row(state, info.user.id)
            if row["mfa_enrolled_at"] is None:
                self._release(state, attempt)
                raise ConflictError("no second factor is set up yet; enrol first")
            if row["mfa_locked_at"] is not None:
                # Checked before the code, so a right one is refused too and
                # a recovery code is not spent.
                self._release(state, attempt)
                raise MfaLocked()
            ok, method = self._spend_factor(
                state, info.user.id, row, code=code, recovery_code=recovery_code
            )
            if not ok:
                AuditLog(state).record(
                    f"user:{info.user.id}",
                    "auth.mfa.failed",
                    "user",
                    info.user.id,
                    details={"method": method},
                    ip=ip,
                )
                if self._count_wrong_code(state, info.user.id, ip=ip, user_agent=user_agent):
                    raise MfaLocked()
                raise InvalidCredentials("wrong code")
            with state.transaction():
                self._succeeded(state, attempt)
                state.execute("UPDATE users SET mfa_failures = 0 WHERE id = ?", [info.user.id])
                notice = (
                    self._sign_in_notice(state, info, key, attempt, ip=ip, user_agent=user_agent)
                    if info.pending
                    else None
                )
                session = self._complete(state, info, ip=ip, user_agent=user_agent)
                left = self._codes_left(state, info.user.id)
                AuditLog(state).record(
                    f"user:{info.user.id}",
                    "auth.mfa.verify",
                    "user",
                    info.user.id,
                    details={"method": method, "step_up": not info.pending},
                    ip=ip,
                )
                if notice is not None:
                    self._notify(state, notice)
        return MfaResult(
            session=session, recovery_codes=None, method=method, recovery_codes_left=left
        )

    def _spend_factor(
        self,
        state: SqliteState,
        user_id: str,
        row: Any,
        *,
        code: str | None,
        recovery_code: str | None,
    ) -> tuple[bool, MfaMethod]:
        """Check a TOTP code (claiming its step) or spend a recovery code."""
        if code:
            box = self._secret_box()
            secret = self._open_secret(box, row["totp_secret_enc"], user_id)
            step = self._totp.verify(secret, code, last_step=row["totp_last_step"], at=self._now())
            # Claim the step atomically: of two parallel checks of one
            # code, only the one whose update lands is accepted.
            if step is not None:
                claimed = state.execute(
                    "UPDATE users SET totp_last_step = ? WHERE id = ?"
                    " AND (totp_last_step IS NULL OR totp_last_step < ?)",
                    [step, user_id, step],
                )
                if claimed.rowcount != 1:
                    step = None
            return step is not None, "totp"
        used = state.execute(
            "UPDATE recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash = ?"
            " AND used_at IS NULL",
            [_iso(self._now()), user_id, hash_code(recovery_code or "")],
        )
        return used.rowcount == 1, "recovery_code"

    def check_reset_factor(
        self,
        user_id: str,
        *,
        code: str | None,
        recovery_code: str | None,
        ip: str | None = None,
    ) -> MfaMethod | None:
        """The second factor of a password reset (REQ-ACCT-REG-8): None when
        the account has none, else the method that passed. Counts toward
        the same second-factor limit as a sign-in. Raises
        :class:`SecondFactorNeeded` when neither code was sent and
        :class:`InvalidCredentials` for a wrong one. Wrong codes count
        toward the lifetime cap too (REQ-ACCT-MFA-10)."""
        with self._state() as state:
            # A lost second factor whose wait is over no longer stands in
            # the way of a person who lost the password too (REQ-ACCT-REG-15).
            self._apply_due_recovery(state, user_id, ip=ip)
            row = self._auth_row(state, user_id)
            if row["mfa_enrolled_at"] is None:
                return None
            if not code and not recovery_code:
                raise SecondFactorNeeded()
            if code and recovery_code:
                raise ValidationError("send exactly one of code or recovery_code")
            user = UserRepository(state).get(user_id)
            key = (user.email or user.id).lower()
            attempt = self._reserve(state, key, ip, "mfa")
            if row["mfa_locked_at"] is not None:
                # Checked before the code, so a right one is refused too and
                # a recovery code is not spent.
                self._release(state, attempt)
                raise MfaLocked()
            ok, method = self._spend_factor(
                state, user_id, row, code=code, recovery_code=recovery_code
            )
            with state.transaction():
                if ok:
                    self._succeeded(state, attempt)
                    state.execute("UPDATE users SET mfa_failures = 0 WHERE id = ?", [user_id])
                AuditLog(state).record(
                    f"user:{user_id}",
                    "auth.mfa.reset_check" if ok else "auth.mfa.failed",
                    "user",
                    user_id,
                    details={"method": method, "reason": "password_reset"},
                    ip=ip,
                )
            if not ok:
                if self._count_wrong_code(state, user_id, ip=ip, user_agent=None):
                    raise MfaLocked()
                raise InvalidCredentials("wrong code")
            return method

    def _count_wrong_code(
        self, state: SqliteState, user_id: str, *, ip: str | None, user_agent: str | None
    ) -> bool:
        """One more wrong code in a row. True when it reached the lifetime
        cap: codes are then off until an admin resets the second factor."""
        with state.transaction():
            [row] = state.execute(
                "UPDATE users SET mfa_failures = mfa_failures + 1 WHERE id = ?"
                " RETURNING mfa_failures",
                [user_id],
            ).fetchall()
            failures = int(row[0])
            if failures < self.settings.max_consecutive_code_failures:
                return False
            locked = state.execute(
                "UPDATE users SET mfa_locked_at = ? WHERE id = ? AND mfa_locked_at IS NULL",
                [_iso(self._now()), user_id],
            )
            if locked.rowcount == 1:
                AuditLog(state).record(
                    f"user:{user_id}",
                    "auth.mfa.locked",
                    "user",
                    user_id,
                    details={"failures": failures},
                    ip=ip,
                )
                self._notify(
                    state, SecurityNotice(user_id, "mfa_locked", ip=ip, user_agent=user_agent)
                )
        return True

    def _sign_in_notice(
        self,
        state: SqliteState,
        info: SessionInfo,
        email_key: str,
        attempt: int,
        *,
        ip: str | None,
        user_agent: str | None,
    ) -> SecurityNotice:
        """Before the full session opens: is this user agent and IP pair
        new for the user in 90 days, and how many tries failed since the
        last completed second factor."""
        ua = (user_agent or "")[:256] or None
        since = _iso(self._now() - timedelta(days=NEW_DEVICE_DAYS))
        seen = state.sql(
            "SELECT 1 FROM sessions WHERE user_id = ? AND mfa_verified_at IS NOT NULL"
            " AND ip IS ? AND user_agent IS ? AND last_seen_at >= ? LIMIT 1",
            [info.user.id, ip, ua, since],
        )
        failed = state.sql(
            "SELECT COUNT(*) AS n FROM login_attempts WHERE email = ? AND success = 0"
            " AND id < ? AND id > COALESCE((SELECT MAX(id) FROM login_attempts"
            " WHERE email = ? AND success = 1 AND stage = 'mfa' AND id < ?), 0)",
            [email_key, attempt, email_key, attempt],
        )
        return SecurityNotice(
            info.user.id,
            "sign_in",
            ip=ip,
            user_agent=ua,
            new_device=not seen,
            failures=int(failed[0]["n"]),
        )

    def _complete(
        self, state: SqliteState, info: SessionInfo, *, ip: str | None, user_agent: str | None
    ) -> NewSession | None:
        """Pending session: replace it with a full one. Full session: mark
        the second factor as fresh (step-up)."""
        now = _iso(self._now())
        if not info.pending:
            state.execute(
                "UPDATE sessions SET mfa_verified_at = ? WHERE id_hash = ?", [now, info.id_hash]
            )
            return None
        state.execute("UPDATE sessions SET revoked_at = ? WHERE id_hash = ?", [now, info.id_hash])
        state.execute("UPDATE users SET last_login_at = ? WHERE id = ?", [now, info.user.id])
        # REQ-ACCT-REG-9: signing in keeps an account that was to be deleted.
        if AccountDeletion(state).cancel(info.user.id, actor=f"user:{info.user.id}", ip=ip):
            self._notify(
                state,
                SecurityNotice(info.user.id, "deletion_cancelled", ip=ip, user_agent=user_agent),
            )
        return self._open_session(
            state, info.user.id, mfa_verified=True, ip=ip, user_agent=user_agent
        )

    def _open_secret(self, box: SecretBox, sealed: str | None, user_id: str) -> str:
        if not sealed:
            raise ConflictError("no second factor is set up yet; enrol first")
        try:
            return box.open(sealed, aad=totp_aad(user_id)).decode()
        except SecretBoxError:
            raise AuthNotConfigured(
                "the second-factor secret cannot be opened; check STONKS_SECRET_KEYS"
            ) from None

    def _store_codes(self, state: SqliteState, user_id: str, codes: Iterable[str]) -> None:
        state.execute("DELETE FROM recovery_codes WHERE user_id = ?", [user_id])
        now = _iso(self._now())
        for code in codes:
            state.execute(
                "INSERT INTO recovery_codes (user_id, code_hash, created_at) VALUES (?, ?, ?)",
                [user_id, hash_code(code), now],
            )

    @staticmethod
    def _codes_left(state: SqliteState, user_id: str) -> int:
        row = state.sql(
            "SELECT COUNT(*) AS n FROM recovery_codes WHERE user_id = ? AND used_at IS NULL",
            [user_id],
        )
        return int(row[0]["n"])

    def regenerate_recovery_codes(
        self, principal: Principal, *, ip: str | None = None
    ) -> list[str]:
        self._require_step_up(principal)
        codes = generate_codes()
        with self._state() as state, state.transaction():
            if self._auth_row(state, principal.user_id)["mfa_enrolled_at"] is None:
                raise ConflictError("no second factor is set up yet")
            self._store_codes(state, principal.user_id, codes)
            AuditLog(state).record(
                principal.actor, "auth.recovery_codes.regenerate", "user", principal.user_id, ip=ip
            )
            self._notify(state, SecurityNotice(principal.user_id, "recovery_codes", ip=ip))
        return codes

    # ---- passkeys (REQ-ACCT-MFA-9, REQ-UX-PHONE-11) ------------------------------

    def _known_passkeys(
        self, state: SqliteState, user_id: str, rp_id: str | None = None
    ) -> list[KnownPasskey]:
        """The person's passkeys (for one site when ``rp_id`` is given)."""
        if not self.settings.passkeys_enabled:
            return []
        rows = state.sql(
            "SELECT id, transports FROM passkeys WHERE user_id = ?"
            " AND (? IS NULL OR rp_id = ?) ORDER BY created_at, id",
            [user_id, rp_id, rp_id],
        )
        return [KnownPasskey(r["id"], tuple(json.loads(r["transports"] or "[]"))) for r in rows]

    def _require_passkeys(self) -> None:
        if not self.settings.passkeys_enabled:
            raise ConflictError("passkeys are switched off on this install")

    def _start_ceremony(
        self, state: SqliteState, session_hash: str, purpose: str, challenge: str
    ) -> None:
        expires = self._now() + timedelta(seconds=CEREMONY_SECONDS)
        state.execute(
            "INSERT INTO passkey_challenges (session_hash, purpose, challenge, expires_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT (session_hash) DO UPDATE SET"
            " purpose = excluded.purpose, challenge = excluded.challenge,"
            " expires_at = excluded.expires_at",
            [session_hash, purpose, challenge, _iso(expires)],
        )

    def _take_challenge(self, state: SqliteState, session_hash: str, purpose: str) -> str | None:
        """Spend the session's challenge (single use, right or wrong)."""
        rows = state.execute(
            "DELETE FROM passkey_challenges WHERE session_hash = ? AND purpose = ?"
            " RETURNING challenge, expires_at",
            [session_hash, purpose],
        ).fetchall()
        if not rows:
            return None
        challenge, expires = rows[0][0], _parse(rows[0][1])
        if expires is None or self._now() >= expires:
            return None
        return str(challenge)

    def passkey_registration_options(
        self, principal: Principal, rp: RelyingParty
    ) -> dict[str, Any]:
        """Options for ``navigator.credentials.create``. A passkey is added
        from a signed-in browser session with a fresh second factor, after
        the authenticator app: the app and the recovery codes stay the way
        back when a phone is lost."""
        require(principal, Permission.ACCOUNT_SELF)
        self._require_step_up(principal)
        self._require_passkeys()
        assert principal.credential_id is not None
        with self._state() as state:
            if self._auth_row(state, principal.user_id)["mfa_enrolled_at"] is None:
                raise ConflictError("set up the authenticator app first")
            user = UserRepository(state).get(principal.user_id)
            ceremony = self._passkeys.registration(
                rp,
                user_handle=user.id.encode(),
                user_name=user.email or user.id,
                display_name=user.display_name,
                exclude=self._known_passkeys(state, user.id, rp.id),
            )
            self._start_ceremony(state, principal.credential_id, "register", ceremony.challenge)
        return ceremony.options

    def add_passkey(
        self,
        principal: Principal,
        rp: RelyingParty,
        credential: dict[str, Any],
        *,
        name: str,
        ip: str | None = None,
    ) -> PasskeyInfo:
        """Check the browser's answer and keep the public key."""
        require(principal, Permission.ACCOUNT_SELF)
        self._require_step_up(principal)
        self._require_passkeys()
        label = (name or "").strip()
        if not label or len(label) > _PASSKEY_NAME_MAX:
            raise ValidationError(f"name must be 1 to {_PASSKEY_NAME_MAX} characters")
        assert principal.credential_id is not None
        with self._state() as state:
            challenge = self._take_challenge(state, principal.credential_id, "register")
            if challenge is None:
                raise InvalidCredentials("the passkey request expired; try again")
            try:
                new = self._passkeys.verify_registration(rp, challenge, credential)
            except PasskeyError as exc:
                _log.info("auth.passkey.add_refused", user_id=principal.user_id, reason=str(exc))
                raise InvalidCredentials("the passkey could not be checked; try again") from None
            if state.sql("SELECT 1 FROM passkeys WHERE id = ?", [new.id]):
                raise ConflictError("this passkey is already added")
            now = _iso(self._now())
            with state.transaction():
                state.execute(
                    "INSERT INTO passkeys (id, user_id, rp_id, name, public_key, sign_count,"
                    " transports, aaguid, backed_up, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        new.id,
                        principal.user_id,
                        rp.id,
                        label,
                        new.public_key,
                        new.sign_count,
                        json.dumps(list(new.transports)),
                        new.aaguid,
                        int(new.backed_up),
                        now,
                    ],
                )
                AuditLog(state).record(
                    principal.actor,
                    "auth.passkey.add",
                    "passkey",
                    new.id,
                    details={"name": label, "backed_up": new.backed_up, "rp_id": rp.id},
                    ip=ip,
                )
                row = state.sql("SELECT * FROM passkeys WHERE id = ?", [new.id])[0]
        return PasskeyInfo.from_row(row)

    def list_passkeys(self, principal: Principal) -> list[PasskeyInfo]:
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM passkeys WHERE user_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
        return [PasskeyInfo.from_row(r) for r in rows]

    def remove_passkey(
        self, principal: Principal, passkey_id: str, *, ip: str | None = None
    ) -> None:
        """Another person's passkey reads as not found. Needs a fresh
        second factor (a stolen session cannot strip a factor)."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state:
            rows = state.sql(
                "SELECT name FROM passkeys WHERE id = ? AND user_id = ?",
                [passkey_id, principal.user_id],
            )
        if not rows:
            raise NotFoundError("passkey not found")
        self._require_step_up(principal)
        with self._state() as state, state.transaction():
            state.execute(
                "DELETE FROM passkeys WHERE id = ? AND user_id = ?",
                [passkey_id, principal.user_id],
            )
            AuditLog(state).record(
                principal.actor,
                "auth.passkey.remove",
                "passkey",
                passkey_id,
                details={"name": rows[0]["name"]},
                ip=ip,
            )

    def passkey_options(self, info: SessionInfo, rp: RelyingParty) -> dict[str, Any]:
        """Options for ``navigator.credentials.get``: the second step of a
        sign-in, or a step-up on a signed-in session."""
        self._require_passkeys()
        with self._state() as state:
            if self._auth_row(state, info.user.id)["mfa_enrolled_at"] is None:
                raise ConflictError("no second factor is set up yet; enrol first")
            known = self._known_passkeys(state, info.user.id, rp.id)
            if not known:
                raise ConflictError("no passkey is set up for this site")
            ceremony = self._passkeys.authentication(rp, allow=known)
            self._start_ceremony(state, info.id_hash, "verify", ceremony.challenge)
        return ceremony.options

    def verify_passkey(
        self,
        info: SessionInfo,
        rp: RelyingParty,
        credential: dict[str, Any],
        *,
        ip: str | None = None,
        user_agent: str | None = None,
    ) -> MfaResult:
        """Check a passkey answer. Counts toward the second-factor limit
        like a code; on a pending session it completes the sign-in."""
        self._require_passkeys()
        key = (info.user.email or info.user.id).lower()
        with self._state() as state:
            attempt = self._reserve(state, key, ip, "mfa")
            challenge = self._take_challenge(state, info.id_hash, "verify")
            if challenge is None:
                self._release(state, attempt)
                raise InvalidCredentials("the passkey request expired; try again")
            ok = False
            try:
                cred_id = self._passkeys.credential_id(credential)
                rows = state.sql(
                    "SELECT * FROM passkeys WHERE id = ? AND user_id = ? AND rp_id = ?",
                    [cred_id, info.user.id, rp.id],
                )
                if rows:
                    count = self._passkeys.verify_authentication(
                        rp,
                        challenge,
                        credential,
                        public_key=bytes(rows[0]["public_key"]),
                        sign_count=int(rows[0]["sign_count"]),
                    )
                    # Claim the counter atomically: of two parallel answers
                    # only the one whose update lands is accepted.
                    claimed = state.execute(
                        "UPDATE passkeys SET sign_count = ?, last_used_at = ?"
                        " WHERE id = ? AND sign_count = ?",
                        [count, _iso(self._now()), cred_id, int(rows[0]["sign_count"])],
                    )
                    ok = claimed.rowcount == 1
            except PasskeyError as exc:
                _log.info("auth.passkey.refused", user_id=info.user.id, reason=str(exc))
            if not ok:
                AuditLog(state).record(
                    f"user:{info.user.id}",
                    "auth.mfa.failed",
                    "user",
                    info.user.id,
                    details={"method": "passkey"},
                    ip=ip,
                )
                raise InvalidCredentials("the passkey was not accepted")
            with state.transaction():
                self._succeeded(state, attempt)
                session = self._complete(state, info, ip=ip, user_agent=user_agent)
                left = self._codes_left(state, info.user.id)
                AuditLog(state).record(
                    f"user:{info.user.id}",
                    "auth.mfa.verify",
                    "user",
                    info.user.id,
                    details={"method": "passkey", "step_up": not info.pending},
                    ip=ip,
                )
        return MfaResult(
            session=session, recovery_codes=None, method="passkey", recovery_codes_left=left
        )

    @staticmethod
    def _require_step_up(principal: Principal) -> None:
        if principal.via != "session" or not principal.mfa_fresh:
            raise StepUpRequired("confirm your second factor in the web app first")

    # ---- the signed-in user ----------------------------------------------------

    def is_active_user(self, user_id: str) -> bool:
        """True while ``user_id`` exists and is not disabled (stream tokens)."""
        with self._state() as state:
            rows = state.sql("SELECT status FROM users WHERE id = ?", [user_id])
        return bool(rows) and rows[0]["status"] == "active"

    def me(self, principal: Principal) -> UserAuthInfo:
        with self._state() as state:
            user = UserRepository(state).get(principal.user_id)
            enrolled = self._auth_row(state, user.id)["mfa_enrolled_at"] is not None
            passkeys = len(self._known_passkeys(state, user.id))
            asked = AccessRequests(state).latest(user.id)
        return UserAuthInfo(
            user=user, mfa_enrolled=enrolled, passkeys=passkeys, access_request=asked
        )

    def set_language(self, principal: Principal, language: UiLanguage | None) -> User:
        """The signed-in person's console language, kept on the account."""
        with self._state() as state:
            return UserRepository(state).set_language(
                principal.user_id, language, actor=principal.actor
            )

    def set_number_locale(self, principal: Principal, locale: str | None) -> User:
        """The signed-in person's region format for figures and dates, kept
        on the account (REQ-QUAL-I18N-4)."""
        from stonks.accounts.users import valid_number_locale

        if locale is not None and not valid_number_locale(locale):
            raise FieldError(
                "number_locale", "locale_unknown", "pick a region format from the list"
            )
        with self._state() as state:
            return UserRepository(state).set_number_locale(
                principal.user_id, locale, actor=principal.actor
            )

    def set_timezone(self, principal: Principal, timezone: str, *, only_if_unset: bool) -> User:
        """The signed-in person's IANA time zone, kept on the account."""
        if known_zone(timezone) is None:
            raise FieldError("timezone", "timezone_unknown", "pick a time zone from the list")
        with self._state() as state:
            return UserRepository(state).set_timezone(
                principal.user_id, timezone, actor=principal.actor, only_if_unset=only_if_unset
            )

    def change_password(
        self, principal: Principal, current: str, new: str, *, ip: str | None = None
    ) -> None:
        """Signs out every other session of the user. It also ends the hold
        on an account whose first password an admin set (REQ-ACCT-AUTH-12),
        and then the new password must be a different one."""
        require(principal, Permission.PASSWORD_CHANGE)
        with self._state() as state:
            row = self._auth_row(state, principal.user_id)
            stored = row["password_hash"]
            if not self._hasher.verify(stored, current or ""):
                raise InvalidCredentials("current password is wrong")
            if row["must_change_password"] and self._hasher.verify(stored, new or ""):
                raise FieldError("password", "password_unchanged", "choose a password of your own")
            user = UserRepository(state).get(principal.user_id)
            new_hash = self._hash(new, email=user.email, name=user.display_name)
            with state.transaction():
                state.execute(
                    "UPDATE users SET password_hash = ?, password_changed_at = ?,"
                    " must_change_password = 0 WHERE id = ?",
                    [new_hash, _iso(self._now()), principal.user_id],
                )
                self._revoke_all(state, principal.user_id, keep=principal.credential_id)
                _revoke_links(state, principal.user_id)
                AuditLog(state).record(
                    principal.actor, "auth.password.change", "user", principal.user_id, ip=ip
                )
                self._notify(state, SecurityNotice(principal.user_id, "password_changed", ip=ip))

    def check_own_password(self, principal: Principal, password: str) -> None:
        """The person types their password again before a step that cannot
        be taken back. Wrong: a 422 field error on ``password``, since the
        session itself is fine."""
        with self._state() as state:
            stored = self._auth_row(state, principal.user_id)["password_hash"]
        if not self._hasher.verify(stored, password or ""):
            raise FieldError("password", "wrong_password", "your password is wrong")

    @property
    def policy(self) -> PasswordPolicy:
        if self._policy is None:
            self._policy = PasswordPolicy()
        return self._policy

    def _hash(self, password: str, *, email: str | None = None, name: str | None = None) -> str:
        """Check ``password`` against the one policy (length, common and
        breached passwords, context words) and hash it. A refusal is a 422
        field error on ``password`` with the policy's code."""
        try:
            self.policy.check(password, email=email, name=name)
            return self._hasher.hash(password)
        except PasswordPolicyError as exc:
            raise FieldError("password", exc.code, str(exc)) from None

    def hash_new_password(self, password: str, *, email: str | None, name: str | None) -> str:
        """The policy check and hash every self-service path uses."""
        return self._hash(password, email=email, name=name)

    def burn_hash(self, password: str) -> None:
        """Spend the time of a hash without keeping one (sign-up answers
        must take the same time whether or not the email is known)."""
        self._hasher.burn(password)

    def set_password_after_reset(
        self,
        state: SqliteState,
        user_id: str,
        password_hash: str,
        *,
        actor: str,
        notice: bool = True,
    ) -> None:
        """A self-service reset, inside the caller's transaction: set the
        hash, sign out every session, revoke every API token and drop the
        Telegram link (as an admin reset does). ``notice=False`` tells
        nobody: a sign-up repeated before the mailbox was proved."""
        if notice:
            self._notify(state, SecurityNotice(user_id, "password_reset"))
        self._set_password(state, user_id, password_hash, own=True)
        self._revoke_tokens(state, user_id)
        self._drop_telegram(state, user_id, actor=actor, reason="password_reset")

    def set_first_password(
        self, state: SqliteState, user_id: str, password_hash: str, *, ip: str | None = None
    ) -> None:
        """Someone with an invite link chose their password (REQ-UX-HELP-8), in
        the caller's transaction. The second factor is set up at the
        sign-in that follows."""
        self._set_password(state, user_id, password_hash, own=True)
        AuditLog(state).record(f"user:{user_id}", "auth.invite.accept", "user", user_id, ip=ip)

    def revoke_credentials(self, state: SqliteState, user_id: str) -> None:
        """Every session and API token of ``user_id``, in the caller's
        transaction (account deletion)."""
        self._revoke_all(state, user_id)
        self._revoke_tokens(state, user_id)
        state.execute("DELETE FROM passkeys WHERE user_id = ?", [user_id])

    # ---- API tokens ------------------------------------------------------------

    def create_token(
        self,
        principal: Principal,
        *,
        name: str,
        scopes: Iterable[ApiScope | str],
        expires_in_days: int | None = TOKEN_MAX_DAYS,
        ip: str | None = None,
        toolsets: Iterable[str] | None = None,
    ) -> tuple[ApiTokenInfo, str]:
        """``(info, token)``; the token is shown once. Tokens come from a
        signed-in session only; ``trade`` and ``admin`` need a step-up.
        ``toolsets`` names the MCP tool groups the token may use (None:
        every group); the API checks the names against the MCP server's."""
        require(principal, Permission.TOKENS_MANAGE)
        wanted = frozenset(ApiScope(s) for s in scopes)
        if not wanted:
            raise ValidationError("a token needs at least one scope")
        extra = wanted - ROLE_SCOPES[principal.role]
        if extra:
            raise PermissionDenied(
                "scopes beyond your role: " + ", ".join(sorted(s.value for s in extra))
            )
        if wanted & {ApiScope.TRADE, ApiScope.ADMIN, ApiScope.LAB_WORKER, ApiScope.DEPLOY_AGENT}:
            self._require_step_up(principal)
        if not (name or "").strip():
            raise ValidationError("name must not be blank")
        groups = None if toolsets is None else sorted(set(toolsets))
        if groups is not None and (not groups or not all(_TOOLSET.match(g) for g in groups)):
            raise ValidationError("toolsets must name at least one MCP tool group")
        token_id, token = mint_api_token()
        now = self._now()
        # Every token expires: 365 days by default and at most (REQ-API-AUTH-9).
        days = TOKEN_MAX_DAYS if expires_in_days is None else expires_in_days
        if not 1 <= days <= TOKEN_MAX_DAYS:
            raise ValidationError(f"a token lasts 1 to {TOKEN_MAX_DAYS} days")
        expires = now + timedelta(days=days)
        ordered = sorted((s.value for s in wanted), key=[s.value for s in ApiScope].index)
        with self._state() as state, state.transaction():
            state.execute(
                "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at,"
                " expires_at, toolsets) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    token_id,
                    principal.user_id,
                    name.strip(),
                    hash_secret(token),
                    json.dumps(ordered),
                    _iso(now),
                    _iso(expires),
                    json.dumps(groups) if groups is not None else None,
                ],
            )
            AuditLog(state).record(
                principal.actor,
                "auth.token.create",
                "api_token",
                token_id,
                details={
                    "scopes": ordered,
                    "expires_at": _iso(expires),
                    "toolsets": groups,
                },
                ip=ip,
            )
            self._notify(
                state,
                SecurityNotice(principal.user_id, "token_created", ip=ip, token_name=name.strip()),
            )
            info = ApiTokenInfo.from_row(
                state.sql("SELECT * FROM api_tokens WHERE id = ?", [token_id])[0]
            )
        return info, token

    def issue_deploy_token(
        self,
        email: str,
        *,
        name: str = "Deployer",
        expires_in_days: int | None = None,
        actor: str = "service:cli",
    ) -> tuple[ApiTokenInfo, str]:
        """``(info, token)`` for the home PC deployer, from the shell (REQ-OPS-CD).
        Shell access implies admin, so no console session or step-up is
        needed, but the token belongs to an active admin and holds only the
        ``deploy_agent`` scope. The caller writes the token to a file; it is
        never printed."""
        with self._state() as state:
            try:
                user = UserRepository(state).get_by_email(normalize_email(email))
            except NotFound:
                raise NotFoundError("no user with that email") from None
        if user.status != "active" or user.role is not Role.ADMIN:
            raise PermissionDenied("the deploy token belongs to an active admin")
        # Every token expires (REQ-API-AUTH-9), the deployer's too.
        days = TOKEN_MAX_DAYS if expires_in_days is None else expires_in_days
        if not 1 <= days <= TOKEN_MAX_DAYS:
            raise ValidationError(f"a token lasts 1 to {TOKEN_MAX_DAYS} days")
        token_id, token = mint_api_token()
        now = self._now()
        expires = now + timedelta(days=days)
        scopes = [ApiScope.DEPLOY_AGENT.value]
        with self._state() as state, state.transaction():
            state.execute(
                "INSERT INTO api_tokens (id, user_id, name, token_hash, scopes, created_at,"
                " expires_at, toolsets) VALUES (?, ?, ?, ?, ?, ?, ?, NULL)",
                [
                    token_id,
                    user.id,
                    name.strip() or "Deployer",
                    hash_secret(token),
                    json.dumps(scopes),
                    _iso(now),
                    _iso(expires),
                ],
            )
            AuditLog(state).record(
                actor,
                "auth.token.create",
                "api_token",
                token_id,
                details={"scopes": scopes, "expires_at": _iso(expires)},
            )
            info = ApiTokenInfo.from_row(
                state.sql("SELECT * FROM api_tokens WHERE id = ?", [token_id])[0]
            )
        return info, token

    def list_tokens(self, principal: Principal) -> list[ApiTokenInfo]:
        with self._state() as state:
            rows = state.sql(
                "SELECT * FROM api_tokens WHERE user_id = ? ORDER BY created_at, id",
                [principal.user_id],
            )
        now = self._now()
        return [ApiTokenInfo.from_row(r, now=now) for r in rows]

    def token_uses(self, principal: Principal, token_id: str) -> list[TokenUse]:
        """The last uses of one of the caller's tokens, newest first
        (revoked tokens too: that is when a person looks). Another person's
        token reads as not found, for admins as well."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state:
            owned = state.sql(
                "SELECT 1 FROM api_tokens WHERE id = ? AND user_id = ?",
                [token_id, principal.user_id],
            )
            if not owned:
                raise NotFoundError(f"token {token_id!r} not found")
            return last_uses(state, token_id)

    def revoke_token(self, principal: Principal, token_id: str, *, ip: str | None = None) -> None:
        """Another user's token reads as not found. Any credential of the
        owner may revoke (a leaked token can revoke itself)."""
        with self._state() as state, state.transaction():
            rows = state.sql(
                "SELECT revoked_at, name FROM api_tokens WHERE id = ? AND user_id = ?",
                [token_id, principal.user_id],
            )
            if not rows:
                raise NotFoundError(f"token {token_id!r} not found")
            if rows[0]["revoked_at"] is None:
                state.execute(
                    "UPDATE api_tokens SET revoked_at = ? WHERE id = ?",
                    [_iso(self._now()), token_id],
                )
                AuditLog(state).record(
                    principal.actor, "auth.token.revoke", "api_token", token_id, ip=ip
                )
                self._notify(
                    state,
                    SecurityNotice(
                        principal.user_id, "token_revoked", ip=ip, token_name=rows[0]["name"]
                    ),
                )

    # ---- user administration (admins, step-up) ---------------------------------

    def list_users(
        self, principal: Principal, *, ip: str | None = None, what: str = "users"
    ) -> list[UserAuthInfo]:
        """Identity and status only: admins never see holdings here. Every
        read is audited as ``admin.read.<what>`` (REQ-ACCT-TEN-7)."""
        require(principal, Permission.USERS_READ)
        with self._state() as state:
            users = [u for u in UserRepository(state).list_all() if u.kind == "human"]
            out = self.sign_in_info(state, users)
            AuditLog(state).record_admin_read(
                principal.actor, what, details={"count": len(out)}, ip=ip
            )
        return out

    def sign_in_info(self, state: SqliteState, users: Iterable[User]) -> list[UserAuthInfo]:
        """``users`` with what the People page shows about their sign-in."""
        now = self._now()
        factor = {
            r["id"]: r
            for r in state.sql(
                "SELECT id, mfa_enrolled_at, mfa_locked_at, password_hash IS NULL AS no_password"
                " FROM users"
            )
        }
        stale = Counter(
            r["user_id"]
            for r in state.sql("SELECT * FROM api_tokens WHERE revoked_at IS NULL")
            if _stale_token(r, now)
        )
        token_use = {
            r["user_id"]: r["used"]
            for r in state.sql(
                "SELECT user_id, MAX(last_used_at) AS used FROM api_tokens"
                " WHERE last_used_at IS NOT NULL GROUP BY user_id"
            )
        }
        cutoff = now - timedelta(days=self.settings.dormant_days)
        return [
            UserAuthInfo(
                u,
                mfa_enrolled=factor[u.id]["mfa_enrolled_at"] is not None,
                mfa_locked=factor[u.id]["mfa_locked_at"] is not None,
                stale_tokens=stale[u.id],
                last_token_used_at=token_use.get(u.id),
                dormant=_dormant(u, token_use.get(u.id), cutoff),
                invited=bool(factor[u.id]["no_password"])
                and u.status == "active"
                and u.email is not None,
            )
            for u in users
        ]

    def sign_in_info_for(self, user_id: str) -> UserAuthInfo:
        """One person, for a caller that checks the permission and audits."""
        with self._state() as state:
            [info] = self.sign_in_info(state, [self._human(UserRepository(state), user_id)])
        return info

    def set_display_name(
        self, principal: Principal, display_name: str, *, ip: str | None = None
    ) -> User:
        """The signed-in person renames themselves (REQ-ACCT-ID-10)."""
        require(principal, Permission.ACCOUNT_SELF)
        name = " ".join((display_name or "").split())
        if not name or len(name) > 100:
            raise ValidationError("a name of 1 to 100 characters is required")
        with self._state() as state, state.transaction():
            repo = UserRepository(state)
            before = self._human(repo, principal.user_id)
            if before.display_name != name:
                state.execute(
                    "UPDATE users SET display_name = ? WHERE id = ?", [name, principal.user_id]
                )
                AuditLog(state).record(
                    principal.actor, "user.display_name", "user", principal.user_id, ip=ip
                )
            return repo.get(principal.user_id)

    def change_email(
        self, principal: Principal, user_id: str, email: str, *, ip: str | None = None
    ) -> UserAuthInfo:
        """An admin changes a person's sign-in email (REQ-ACCT-ID-10, fresh
        second factor). An audit row records it, and the person is told in
        their feed (and by push or Telegram when they have them). Links sent
        to the old address stop working. The old address is not written to
        the audit row: it is personal data."""
        from stonks.accounts.shares import move_shares
        from stonks.signup.tokens import AccountTokens

        require(principal, Permission.USERS_MANAGE)
        address = normalize_email(email or "")
        if "@" not in address or address.startswith("@") or address.endswith("@"):
            raise ValidationError("a valid email is required")
        with self._state() as state, state.transaction():
            repo = UserRepository(state)
            user = self._human(repo, user_id)
            if user.deleted:
                raise ConflictError("this account was deleted")
            if user.email == address:
                return self.sign_in_info(state, [user])[0]
            taken = state.sql(
                "SELECT id FROM users WHERE email = ? AND id <> ?", [address, user_id]
            )
            if taken:
                raise ConflictError("a user with that email already exists")
            state.execute("UPDATE users SET email = ? WHERE id = ?", [address, user_id])
            if user.email:
                # Portfolios shared with the person follow them to the new address.
                move_shares(state, user.email, address)
            AccountTokens(state).revoke_all(user_id)
            # A reset of two-step sign-in confirmed from the old mailbox is void.
            RecoveryRequests(state).cancel(user_id, actor=principal.actor, now=self._now())
            AuditLog(state).record(
                principal.actor,
                "user.email",
                "user",
                user_id,
                details={"by_admin": True},
                ip=ip,
            )
            self._notify(state, SecurityNotice(user_id, "email_changed"))
            [info] = self.sign_in_info(state, [repo.get(user_id)])
        return info

    def create_user(
        self,
        principal: Principal,
        *,
        email: str,
        display_name: str,
        role: Role,
        password: str,
        ip: str | None = None,
    ) -> UserAuthInfo:
        require(principal, Permission.USERS_MANAGE)
        return self._create_user(
            principal.actor, email=email, display_name=display_name, role=role, password=password
        )

    def _create_user(
        self, actor: str, *, email: str, display_name: str, role: Role, password: str
    ) -> UserAuthInfo:
        """The person changes ``password`` at their first sign-in, before
        anything else opens (REQ-ACCT-AUTH-12)."""
        password_hash = self._hash(password, email=normalize_email(email or ""), name=display_name)
        with self._state() as state, state.transaction():
            info = self.add_person(state, actor, email=email, display_name=display_name, role=role)
            state.execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?,"
                " must_change_password = 1 WHERE id = ?",
                [password_hash, _iso(self._now()), info.user.id],
            )
        return replace(info, invited=False)

    def add_person(
        self, state: SqliteState, actor: str, *, email: str, display_name: str, role: Role
    ) -> UserAuthInfo:
        """A new account with no password, in the caller's transaction.
        Nobody can sign in to it until one is set."""
        email = normalize_email(email or "")
        if "@" not in email:
            raise ValidationError("a valid email is required")
        repo = UserRepository(state)
        try:
            repo.get_by_email(email)
        except NotFound:
            pass
        else:
            raise ConflictError("a user with that email already exists")
        user = repo.create(display_name=display_name, role=Role(role), actor=actor, email=email)
        return UserAuthInfo(user=user, mfa_enrolled=False, invited=True)

    def update_user(
        self,
        principal: Principal,
        user_id: str,
        *,
        role: Role | None = None,
        status: Literal["active", "disabled"] | None = None,
        ip: str | None = None,
    ) -> UserAuthInfo:
        """Change role or status. Disabling revokes every session and token
        (the repository also pauses approve and auto follows), and a demotion
        to viewer or deputy pauses them too. The last active
        admin can't be demoted or disabled."""
        require(principal, Permission.USERS_MANAGE)
        return self._update_user(principal.actor, user_id, role=role, status=status, ip=ip)

    def _update_user(
        self,
        actor: str,
        user_id: str,
        *,
        role: Role | None = None,
        status: Literal["active", "disabled"] | None = None,
        ip: str | None = None,
    ) -> UserAuthInfo:
        with self._state() as state, state.transaction():
            repo = UserRepository(state)
            user = self._human(repo, user_id)
            if user.deleted and (status == "active" or role is not None):
                raise ConflictError("this account was deleted")
            losing_admin = user.role is Role.ADMIN and (
                (role is not None and Role(role) is not Role.ADMIN) or status == "disabled"
            )
            if losing_admin and user.status == "active":
                admins = state.sql(
                    "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND status = 'active'"
                    " AND kind = 'human'"
                )[0]["n"]
                if admins <= 1:
                    raise ConflictError("the last active admin can't be demoted or disabled")
            if role is not None and Role(role) is not user.role:
                base_role, is_deputy = stored_role(role)
                state.execute(
                    "UPDATE users SET role = ?, is_deputy = ? WHERE id = ?",
                    [base_role, is_deputy, user_id],
                )
                AuditLog(state).record(
                    actor,
                    "user.role",
                    "user",
                    user_id,
                    details={"from": user.role.value, "to": Role(role).value},
                    ip=ip,
                )
                self._notify(state, SecurityNotice(user_id, "role_changed", role=Role(role).value))
                if not Role(role).can_trade:
                    # a viewer or a deputy may not trade: their books stop sending orders
                    repo.pause_trading_follows(user_id, "user_viewer", actor=actor)
                else:
                    settle_granted(state, user_id, actor=actor, now=self._now())
            if status is not None and status != user.status:
                # Notices reach active accounts only, so the one about the
                # disable is queued while the account is still active.
                if status == "disabled":
                    self._notify(state, SecurityNotice(user_id, "account_disabled"))
                repo.set_status(user_id, status, actor=actor)
                if status == "active":
                    self._notify(state, SecurityNotice(user_id, "account_enabled"))
                if status == "disabled":
                    self._end_everything(state, user_id, actor=actor)
            updated = repo.get(user_id)
            [info] = self.sign_in_info(state, [updated])
        return info

    def locked_seconds(self, emails: Iterable[str]) -> dict[str, int]:
        """The people locked out after failed sign-ins, with the seconds
        left (the people portal)."""
        out: dict[str, int] = {}
        with self._state() as state:
            for email in emails:
                lock = lockout.person_lock(
                    state, self.settings, self._now(), normalize_email(email)
                )
                if lock is not None:
                    out[email] = lock.seconds
        return out

    def sign_out_person(self, principal: Principal, user_id: str, *, ip: str | None = None) -> int:
        """Admin signs a person out of every browser (REQ-ACCT-PPL-9).
        Their API tokens go on. Returns how many sessions ended."""
        require(principal, Permission.USERS_MANAGE)
        if user_id == principal.user_id:
            raise ConflictError("sign out your own devices from Profile")
        with self._state() as state, state.transaction():
            self._human(UserRepository(state), user_id)
            return self._sign_out_everywhere(state, user_id, actor=principal.actor, ip=ip)

    def sign_out_from_shell(self, email: str, *, actor: str = "service:cli") -> int:
        """End every session of one person (REQ-ACCT-SESS-9)."""
        user_id = self._id_by_email(email)
        with self._state() as state, state.transaction():
            return self._sign_out_everywhere(state, user_id, actor=actor)

    def sign_out_everyone_from_shell(self, *, actor: str = "service:cli") -> tuple[int, int]:
        """End every session of everyone at once (REQ-ACCT-SESS-9): all or
        none. API tokens go on. Returns ``(people, sessions)`` signed out."""
        with self._state() as state, state.transaction():
            rows = state.sql(
                "SELECT DISTINCT user_id FROM sessions WHERE revoked_at IS NULL ORDER BY user_id"
            )
            counts = [
                self._sign_out_everywhere(state, str(r["user_id"]), actor=actor) for r in rows
            ]
        people = sum(1 for n in counts if n)
        _log.warning("auth.session.revoke_everyone", people=people, sessions=sum(counts))
        return people, sum(counts)

    def _sign_out_everywhere(
        self, state: SqliteState, user_id: str, *, actor: str, ip: str | None = None
    ) -> int:
        """End a person's sessions, half-finished sign-ins too, and tell
        them. Returns how many were signed in."""
        [row] = state.sql(
            "SELECT COUNT(*) AS n FROM sessions WHERE user_id = ? AND revoked_at IS NULL"
            " AND mfa_verified_at IS NOT NULL AND expires_at > ? AND last_seen_at > ?",
            [
                user_id,
                _iso(self._now()),
                _iso(self._now() - timedelta(hours=self.settings.session_idle_hours)),
            ],
        )
        count = int(row["n"])
        self._revoke_all(state, user_id)
        AuditLog(state).record(
            actor, "auth.session.revoke_all", "user", user_id, details={"count": count}, ip=ip
        )
        if count:
            self._notify(state, SecurityNotice(user_id, "signed_out_by_admin"))
        return count

    def unlock_sign_in(self, principal: Principal, user_id: str, *, ip: str | None = None) -> int:
        """Admin lifts a lock-out after failed sign-ins (REQ-ACCT-PPL-9).
        An address that other people's tries lock for the person opens too,
        or the unlock would not let them in. The tries stay on record.
        Returns how many stopped counting; with none, nothing is written."""
        require(principal, Permission.USERS_MANAGE)
        with self._state() as state, state.transaction():
            user = self._human(UserRepository(state), user_id)
            key = normalize_email(user.email or user.id)
            done = lockout.clear(state, self.settings, self._now(), key)
            if done.tries:
                AuditLog(state).record(
                    principal.actor,
                    "auth.unlock",
                    "user",
                    user_id,
                    details={"tries": done.tries, "addresses": done.addresses},
                    ip=ip,
                )
                self._notify(state, SecurityNotice(user_id, "sign_in_unlocked"))
        return done.tries

    def reset_password(
        self, principal: Principal, user_id: str, new_password: str, *, ip: str | None = None
    ) -> None:
        """Admin sets a new password. The user's sessions are signed out and
        their API tokens revoked (a reset usually means a suspected leak)."""
        require(principal, Permission.USERS_MANAGE)
        with self._state() as state:
            target = self._human(UserRepository(state), user_id)
        if target.deleted:
            raise ConflictError("this account was deleted")
        new_hash = self._hash(new_password, email=target.email, name=target.display_name)
        with self._state() as state, state.transaction():
            self._human(UserRepository(state), user_id)
            self._notify(state, SecurityNotice(user_id, "password_reset"))
            self._set_password(state, user_id, new_hash)
            self._revoke_tokens(state, user_id)
            self._drop_telegram(state, user_id, actor=principal.actor, reason="password_reset")
            AuditLog(state).record(principal.actor, "auth.password.reset", "user", user_id, ip=ip)

    def reset_mfa(self, principal: Principal, user_id: str, *, ip: str | None = None) -> None:
        """Clear a user's second factor (lost phone and codes). They enrol
        again at the next login. Sessions and API tokens are revoked."""
        require(principal, Permission.USERS_MANAGE)
        self._reset_mfa(principal.actor, user_id, ip=ip)

    def _reset_mfa(self, actor: str, user_id: str, *, ip: str | None = None) -> None:
        with self._state() as state, state.transaction():
            self._human(UserRepository(state), user_id)
            self._clear_mfa(state, user_id, actor=actor)
            # Any waiting self-service request is moot now.
            RecoveryRequests(state).cancel(user_id, actor=actor, now=self._now())
            AuditLog(state).record(actor, "auth.mfa.reset", "user", user_id, ip=ip)

    def _clear_mfa(self, state: SqliteState, user_id: str, *, actor: str) -> None:
        """Clear the second factor in the caller's transaction: the person
        sets up a new one at the next sign-in. Sessions, API tokens and the
        Telegram link go too."""
        self._notify(state, SecurityNotice(user_id, "mfa_reset"))
        state.execute(
            "UPDATE users SET totp_secret_enc = NULL, mfa_enrolled_at = NULL,"
            " totp_last_step = NULL, mfa_failures = 0, mfa_locked_at = NULL WHERE id = ?",
            [user_id],
        )
        state.execute("DELETE FROM recovery_codes WHERE user_id = ?", [user_id])
        state.execute("DELETE FROM passkeys WHERE user_id = ?", [user_id])
        self._revoke_all(state, user_id)
        self._revoke_tokens(state, user_id)
        self._drop_telegram(state, user_id, actor=actor, reason="mfa_reset")

    def _apply_due_recovery(self, state: SqliteState, user_id: str, *, ip: str | None) -> None:
        """A confirmed request to reset a lost second factor whose wait is
        over (REQ-ACCT-REG-15) takes effect now: the password or a reset
        link was just checked, and the person sets up a new authenticator next."""
        with state.transaction():
            due = RecoveryRequests(state).take_due(user_id, now=self._now())
            if due is None:
                return
            actor = f"user:{user_id}"
            self._clear_mfa(state, user_id, actor=actor)
            AuditLog(state).record(
                actor, "auth.mfa.recovered", "user", user_id, details={"request": due.id}, ip=ip
            )

    @staticmethod
    def _human(repo: UserRepository, user_id: str) -> User:
        try:
            user = repo.get(user_id)
        except NotFound:
            raise NotFoundError(f"user {user_id!r} not found") from None
        if user.kind != "human":
            raise NotFoundError(f"user {user_id!r} not found")
        return user

    def _end_everything(self, state: SqliteState, user_id: str, *, actor: str) -> None:
        """A disable ends every way in and out at once, in the caller's
        transaction: sessions, API tokens (MCP included), email links, the
        Telegram link and push devices (REQ-QUAL-OPEN-22, REQ-NOTIF-SEC-3).
        Queued deliveries are cancelled by the worker at send time
        (REQ-NOTIF-DELIV-11). Queued lab jobs are cancelled and running ones
        finish (REQ-LAB-ROLE-11). Re-enabling restores none of them."""
        from stonks.lab.owner_jobs import cancel_queued_lab_jobs
        from stonks.notify.webpush import revoke_user_devices

        self._revoke_all(state, user_id)
        _revoke_links(state, user_id)
        self._revoke_tokens(state, user_id)
        self._drop_telegram(state, user_id, actor=actor, reason="user_disabled")
        revoke_user_devices(state, user_id, reason="user_disabled", actor=actor, now=self._now())
        cancel_queued_lab_jobs(state, user_id, actor=actor)

    def _revoke_tokens(self, state: SqliteState, user_id: str) -> int:
        """Returns how many still worked."""
        now = _iso(self._now())
        [row] = state.sql(
            "SELECT COUNT(*) AS n FROM api_tokens WHERE user_id = ? AND revoked_at IS NULL"
            " AND (expires_at IS NULL OR expires_at > ?)",
            [user_id, now],
        )
        state.execute(
            "UPDATE api_tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            [now, user_id],
        )
        return int(row["n"])

    def _drop_telegram(self, state: SqliteState, user_id: str, *, actor: str, reason: str) -> bool:
        """A reset usually means a suspected leak, and a linked Telegram chat
        acts as the person. Drop the link and any unused link code. True
        when a chat was linked."""
        links = state.sql("SELECT chat_id FROM telegram_links WHERE user_id = ?", [user_id])
        state.execute("DELETE FROM telegram_links WHERE user_id = ?", [user_id])
        state.execute(
            "DELETE FROM telegram_link_codes WHERE user_id = ? AND used_at IS NULL", [user_id]
        )
        for row in links:
            AuditLog(state).record(
                actor,
                "telegram.unlink",
                "telegram_chat",
                row["chat_id"],
                details={"reason": reason},
            )
        return bool(links)

    def _set_password(
        self, state: SqliteState, user_id: str, password_hash: str, *, own: bool = False
    ) -> None:
        """``own``: the person chose it, so nothing asks them to change it.
        Otherwise a first password waits to be changed, and a reset by an
        admin before the person signed in does not end that wait."""
        state.execute(
            "UPDATE users SET password_hash = ?, password_changed_at = ?,"
            " must_change_password = CASE WHEN ? THEN 0 WHEN password_hash IS NULL THEN 1"
            " ELSE must_change_password END"
            " WHERE id = ?",
            [password_hash, _iso(self._now()), int(own), user_id],
        )
        self._revoke_all(state, user_id)
        _revoke_links(state, user_id)

    # ---- bootstrap (CLI, shell access implies admin) ---------------------------

    def is_configured(self) -> bool:
        """True once someone can sign in: a person with a password, a live
        API token, or the shared ``STONKS_API_TOKEN``. Before that the API
        answers ``not_configured`` (REQ-API-CORE-19)."""
        if self._legacy_token():
            return True
        with self._state() as state:
            rows = state.sql(
                "SELECT 1 FROM users WHERE password_hash IS NOT NULL"
                " UNION ALL SELECT 1 FROM api_tokens WHERE revoked_at IS NULL LIMIT 1"
            )
        return bool(rows)

    def bootstrap_admin(self, email: str, password: str, *, actor: str = "service:cli") -> User:
        """Give the bootstrap admin (``usr_owner``) an email and a password so
        the first login works. Refused once it already has a password (use
        :meth:`set_password_by_email` to reset)."""
        email = normalize_email(email or "")
        new_hash = self._hash(password, email=email)
        if "@" not in email:
            raise ValidationError("a valid email is required")
        with self._state() as state, state.transaction():
            repo = UserRepository(state)
            try:
                owner = repo.get(DEFAULT_OWNER_ID)
            except NotFound:
                raise ConflictError("run `stonks db init` first") from None
            if self._auth_row(state, owner.id)["password_hash"] is not None:
                raise ConflictError("the bootstrap admin already has a password; reset it instead")
            try:
                other = repo.get_by_email(email)
            except NotFound:
                other = None
            if other is not None and other.id != owner.id:
                raise ConflictError("another user already has that email")
            state.execute("UPDATE users SET email = ? WHERE id = ?", [email, owner.id])
            self._set_password(state, owner.id, new_hash, own=True)
            AuditLog(state).record(actor, "auth.bootstrap", "user", owner.id)
            return repo.get(owner.id)

    # Shell access implies admin: these act for the operator, by email, and
    # skip the step-up a browser session needs (there is no session).

    def create_user_from_shell(
        self,
        *,
        email: str,
        display_name: str,
        role: Role,
        password: str,
        actor: str = "service:cli",
    ) -> UserAuthInfo:
        return self._create_user(
            actor, email=email, display_name=display_name, role=role, password=password
        )

    def update_user_from_shell(
        self,
        email: str,
        *,
        role: Role | None = None,
        status: Literal["active", "disabled"] | None = None,
        actor: str = "service:cli",
    ) -> UserAuthInfo:
        return self._update_user(actor, self._id_by_email(email), role=role, status=status)

    def reset_mfa_from_shell(self, email: str, *, actor: str = "service:cli") -> str:
        """Clear a person's second factor from the shell: the way back in for
        a sole admin who lost the authenticator and the recovery codes."""
        user_id = self._id_by_email(email)
        self._reset_mfa(actor, user_id)
        return user_id

    def reset_all_mfa_from_shell(self, *, actor: str = "service:cli") -> list[str]:
        """Clear every person's second factor (REQ-ACCT-OPS-7): the way back
        when the master key is lost and no sealed secret opens. Everyone is
        signed out and enrols again at the next sign-in. Returns the ids
        reset; people with no factor are left alone."""
        with self._state() as state:
            rows = state.sql(
                "SELECT id FROM users WHERE kind = 'human' AND (totp_secret_enc IS NOT NULL"
                " OR mfa_enrolled_at IS NOT NULL"
                " OR id IN (SELECT user_id FROM passkeys)"
                " OR id IN (SELECT user_id FROM recovery_codes)) ORDER BY id"
            )
        done = [str(r["id"]) for r in rows]
        for user_id in done:
            self._reset_mfa(actor, user_id)
        _log.warning("auth.mfa.reset_all", count=len(done), actor=actor)
        return done

    def _id_by_email(self, email: str) -> str:
        with self._state() as state:
            try:
                return UserRepository(state).get_by_email(normalize_email(email or "")).id
            except NotFound:
                raise NotFoundError("no user with that email") from None

    def set_password_by_email(
        self, email: str, password: str, *, actor: str = "service:cli"
    ) -> User:
        new_hash = self._hash(password, email=normalize_email(email or ""))
        with self._state() as state, state.transaction():
            try:
                user = UserRepository(state).get_by_email(email)
            except NotFound:
                raise NotFoundError("no user with that email") from None
            self._notify(state, SecurityNotice(user.id, "password_reset"))
            self._set_password(state, user.id, new_hash)
            self._revoke_tokens(state, user.id)
            self._drop_telegram(state, user.id, actor=actor, reason="password_reset")
            AuditLog(state).record(actor, "auth.password.reset", "user", user.id)
            return user


def _stale_token(row: Any, now: datetime) -> bool:
    """A token that still opens something and was not used (or, never used,
    not made) in the last :data:`TOKEN_STALE_DAYS` days."""
    if row["revoked_at"] is not None:
        return False
    expires = _parse(row["expires_at"])
    if expires is not None and now >= expires:
        return False
    last = _parse(row["last_used_at"] or row["created_at"])
    return last is not None and now - last >= timedelta(days=TOKEN_STALE_DAYS)


_TOOLSET = re.compile(r"^[a-z][a-z0-9_]{0,63}$")


def _dormant(user: User, token_used: str | None, cutoff: datetime) -> bool:
    """No sign-in and no token use since ``cutoff``; an account newer than
    that is never dormant. A disabled or deleted account is not counted."""
    if user.status != "active" or user.deleted:
        return False
    seen = [_parse(t) for t in (user.last_login_at, token_used, user.created_at)]
    aware = [t if t.tzinfo else t.replace(tzinfo=UTC) for t in seen if t is not None]
    newest = max(aware, default=None)
    return newest is not None and newest < cutoff


def _toolsets(raw: str | None) -> tuple[str, ...] | None:
    """A token's stored MCP tool groups; NULL means every group."""
    if raw is None:
        return None
    return tuple(str(g) for g in json.loads(raw))


def _revoke_links(state: SqliteState, user_id: str) -> None:
    """Revoke the user's open email links (confirm, reset): a link leaked
    before a password change or a disable must not outlive it (review L3)."""
    from stonks.signup.tokens import AccountTokens

    AccountTokens(state).revoke_all(user_id)
