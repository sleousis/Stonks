"""``SignupService``: self-service accounts (docs/design/open-signup.md).

Transport-neutral, like :class:`~stonks.auth.service.AuthService`: the
REST routes in ``api/routers/auth.py`` and the CLI call it. Every step
writes its ``audit_log`` row in the same transaction as the change, and no
audit detail ever holds an email, a name or a password (the table is append
only, so nothing written there could be erased later).

Enumeration safety (REQ-ACCT-SIGNUP-9): :meth:`sign_up`, :meth:`resend` and
:meth:`forgot_password` give the same answer and do the same work for a
known and an unknown email. Sign-up always checks the password policy and
runs argon2; a known address gets the "already registered" email (S3)
instead of a new account.
"""

from __future__ import annotations

import json
import sqlite3
import unicodedata
import uuid
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal

from stonks.accounts import AuditLog, NotFound, Role, User, UserRepository
from stonks.accounts.consents import ConsentService
from stonks.accounts.hooks.base import EraseContext, account_hooks
from stonks.accounts.models import ApprovalReason
from stonks.accounts.users import normalize_email
from stonks.app.errors import (
    ConflictError,
    FieldError,
    NotFoundError,
    RateLimitedError,
    ValidationError,
)
from stonks.auth.client_key import rate_key
from stonks.auth.geoip import CountryLookup, NoCountry
from stonks.auth.mfa_recovery import RecoveryRequests
from stonks.auth.notices import describe_place
from stonks.auth.passwords import MAX_LENGTH, MIN_LENGTH
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.auth.service import AuthService, SessionInfo, UserAuthInfo
from stonks.core.zones import DEFAULT_ZONE, known_zone
from stonks.logging import get_logger
from stonks.notify.events import Audience, Event
from stonks.signup import mailer as mails
from stonks.signup.captcha import CaptchaVerifier, build_verifier
from stonks.signup.email_policy import DefaultEmailPolicy, EmailDomainPolicy, EmailRejected
from stonks.signup.errors import CaptchaFailed, EmailUnavailable, LinkRefused, SignupClosed
from stonks.signup.limits import SignupLimits
from stonks.signup.mailer import TransactionalMailer, queue_security_email
from stonks.signup.settings import SignupMode, SignupSettings, effective_mode
from stonks.signup.tokens import AccountTokens, LinkError, Purpose
from stonks.store.state import SqliteState

_log = get_logger("stonks.signup")

StateFactory = Callable[[], AbstractContextManager[SqliteState]]
Clock = Callable[[], datetime]
Publish = Callable[[SqliteState, Event], None]
SignupStatus = Literal["check_email", "awaiting_approval"]
VerifyStatus = Literal["verified", "awaiting_approval"]

NAME_MAX = 80

#: Zero-width joiners that some scripts (Persian, Indic, emoji) need inside
#: a name. Every other invisible format or control character is refused.
_NAME_JOINERS = frozenset({"\u200c", "\u200d"})


def clean_display_name(raw: str | None) -> str:
    """A sign-up name in any script (REQ-QUAL-I18N-8): spaces collapsed and
    Unicode NFC, so the same name typed two ways is stored once. Control
    and hidden format characters (a right-to-left override, a zero-width
    space) are refused, since they make one name look like another."""
    name = unicodedata.normalize("NFC", " ".join((raw or "").split()))
    if not 1 <= len(name) <= NAME_MAX:
        raise FieldError("display_name", "name_invalid", f"use 1 to {NAME_MAX} characters")
    hidden = {"Cc", "Cf", "Cs", "Co"}
    if any(unicodedata.category(ch) in hidden and ch not in _NAME_JOINERS for ch in name):
        raise FieldError("display_name", "name_invalid", "remove hidden characters from the name")
    return name


ANONYMOUS = "anonymous"

#: Most refused sign-ups the audit log takes in an hour, over all addresses.
BLOCKED_ROWS_PER_HOUR = 200
SYSTEM = "service:system"

#: Console paths the emails link to (the token rides in the fragment).
VERIFY_PATH = "/signup/verify#t="
RESET_PATH = "/password/reset#t="
SIGN_IN_PATH = "/login"
FORGOT_PATH = "/password/forgot"
RECOVERY_PATH = "/recovery/confirm#t="
INVITE_PATH = "/password/invite#t="
PROFILE_SECURITY_PATH = "/profile#security"
SIGNUPS_LINK = "/admin/users?view=signups"


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def _publish_default(state: SqliteState, event: Event) -> None:
    from stonks.notify.router import configured_router

    configured_router(state).publish(event)


@dataclass(frozen=True)
class SignupConfig:
    mode: str
    email_available: bool
    captcha_provider: str
    captcha_site_key: str
    versions: dict[str, int]
    password_min: int = MIN_LENGTH
    password_max: int = MAX_LENGTH


@dataclass(frozen=True)
class Invite:
    """An invite that went out, or waits for the admin to hand it over."""

    person: UserAuthInfo
    #: The link was mailed to the person. The admin never sees it then.
    emailed: bool
    #: Only when this server can't send email: the one-time link to pass on
    #: (a path when no public address is set). Never stored or logged.
    url: str | None
    expires_at: str


class SignupService:
    def __init__(
        self,
        state_factory: StateFactory,
        *,
        auth: AuthService,
        settings: Callable[[], SignupSettings],
        mailer: TransactionalMailer,
        email_policy: EmailDomainPolicy | None = None,
        captcha: Callable[[SignupSettings], CaptchaVerifier] | None = None,
        publish: Publish | None = None,
        clock: Clock | None = None,
        data_dir: Callable[[], Path] | None = None,
        country: Callable[[], CountryLookup] | None = None,
    ) -> None:
        self._state_factory = state_factory
        #: The country of a sign-up IP (REQ-ACCT-REG-14); none without a
        #: geo-IP file (``[accounts] geoip_country_file``).
        self._country = country or NoCountry
        self._auth = auth
        self._settings = settings
        self.mailer = mailer
        self._email_policy = email_policy or DefaultEmailPolicy(settings)
        self._captcha = captcha or (lambda s: build_verifier(s))
        self._publish = publish or _publish_default
        self._clock = clock or (lambda: datetime.now(UTC))
        self._data_dir = data_dir

    # ---- plumbing ------------------------------------------------------------

    @contextmanager
    def _state(self) -> Iterator[SqliteState]:
        with self._state_factory() as state:
            yield state

    def _now(self) -> datetime:
        return self._clock().astimezone(UTC)

    def _limits(self, state: SqliteState, s: SignupSettings) -> SignupLimits:
        return SignupLimits(state, s, self._clock)

    def _tokens(self, state: SqliteState) -> AccountTokens:
        return AccountTokens(state, clock=self._clock)

    @property
    def settings(self) -> SignupSettings:
        return self._settings()

    @property
    def https(self) -> bool:
        """The console is reached over HTTPS (the public base URL says so)."""
        return (self.mailer.base_url or "").startswith("https://")

    def mode(self, s: SignupSettings | None = None) -> SignupMode:
        """The mode in force: Open only with HTTPS and working email
        (REQ-ACCT-REG-13, Owner S5)."""
        s = s or self._settings()
        return effective_mode(s.mode, https=self.https, email=self.mailer.available)

    # ---- public config -------------------------------------------------------

    def config(self) -> SignupConfig:
        s = self._settings()
        return SignupConfig(
            mode=self.mode(s),
            email_available=self.mailer.available,
            captcha_provider=s.captcha,
            captcha_site_key=s.captcha_site_key if s.captcha != "none" else "",
            versions=s.versions,
        )

    # ---- sign-up ---------------------------------------------------------------

    def sign_up(
        self,
        *,
        email: str,
        display_name: str,
        password: str,
        accept_terms: bool,
        accept_risk: bool,
        honeypot: str | None = None,
        captcha_token: str | None = None,
        timezone: str | None = None,
        ip: str | None = None,
    ) -> SignupStatus:
        """``timezone`` is the browser's IANA zone. One this server does not
        know is left out: it never stops a sign-up."""
        s = self._settings()
        zone = known_zone(timezone)
        email_works = self.mailer.available
        neutral: SignupStatus = "check_email" if email_works else "awaiting_approval"
        with self._state() as state:
            if self.mode(s) == "closed":
                self._blocked(state, "closed", ip)
                raise SignupClosed()
            try:
                self._limits(state, s).reserve(ip, "signup")
            except RateLimitedError:
                self._blocked(state, "rate_limited", ip)
                raise
            if honeypot:
                # A bot: the normal answer, nothing created, nothing sent.
                self._auth.burn_hash(password)
                self._blocked(state, "honeypot", ip)
                return neutral
        if not self._captcha(s).verify(captcha_token, ip):
            with self._state() as state:
                self._blocked(state, "captcha", ip)
            raise CaptchaFailed()
        if not accept_terms:
            raise FieldError("accept_terms", "consent_missing", "accept this to create an account")
        if not accept_risk:
            raise FieldError("accept_risk", "consent_missing", "accept this to create an account")
        try:
            address = self._email_policy.check(email)
        except EmailRejected as exc:
            if exc.code == "email_domain_blocked":
                with self._state() as state:
                    self._blocked(state, "domain", ip)
            raise FieldError("email", exc.code, str(exc)) from None
        name = clean_display_name(display_name)
        # Always the policy and argon2, for a new and a known address alike.
        password_hash = self._auth.hash_new_password(password, email=address, name=name)
        # The answer depends only on whether this server can send email,
        # never on the address (REQ-ACCT-SIGNUP-9): an account held by the
        # daily cap still gets a confirmation link, so it answers
        # ``check_email`` like a known address does.
        with self._state() as state:
            existing = self._by_email(state, address)
            if existing is not None:
                self._existing(state, s, existing, name, password_hash, zone)
                return neutral
            try:
                self._create(state, s, address, name, password_hash, ip, zone)
            except sqlite3.IntegrityError:
                # A parallel sign-up with the same email won the UNIQUE.
                existing = self._by_email(state, address)
                if existing is not None:
                    self._existing(state, s, existing, name, password_hash, zone)
            return neutral

    def _create(
        self,
        state: SqliteState,
        s: SignupSettings,
        address: str,
        name: str,
        password_hash: str,
        ip: str | None,
        timezone: str | None = None,
    ) -> SignupStatus:
        limits = self._limits(state, s)
        user_id = f"usr_{uuid.uuid4().hex[:12]}"
        now = self._now()
        role = Role(s.default_role)
        audit = AuditLog(state)
        with state.transaction():
            # Inside BEGIN IMMEDIATE, so a parallel burst can't all read the
            # count below the cap (review M2).
            reason: ApprovalReason | None = None
            if not self.mailer.available:
                reason = "no_email"
            elif limits.over_daily_cap():
                reason = "cap"
            status: SignupStatus = "awaiting_approval" if reason == "no_email" else "check_email"
            state.execute(
                "INSERT INTO users (id, kind, email, display_name, role, timezone, created_at,"
                " password_hash, password_changed_at, origin, approval, approval_reason,"
                " timezone_set_at)"
                " VALUES (?, 'human', ?, ?, ?, ?, ?, ?, ?, 'self', ?, ?, ?)",
                [
                    user_id,
                    address,
                    name,
                    role.value,
                    timezone or DEFAULT_ZONE,
                    _iso(now),
                    password_hash,
                    _iso(now),
                    "pending" if reason else None,
                    reason,
                    _iso(now) if timezone else None,
                ],
            )
            actor = f"user:{user_id}"
            audit.record(
                actor,
                "signup.created",
                "user",
                user_id,
                details={"role": role.value, "mode": self.mode(s), "status": status},
                ip=ip,
            )
            ConsentService(state).accept(user_id, s.versions, s.versions, actor=actor, ip=ip)
            if reason != "no_email":
                # Past the cap too: the mailbox must be proved as well as
                # approved (review M4).
                self._send_verify(state, s, user_id, address, name)
            if reason is not None:
                self._request_approval(state, s, user_id, name, reason)
            self._alert_surge(state, s, now)
            if s.notify_admins == "every_account" and reason is None:
                self._notify(
                    state,
                    f"New account: {name}",
                    "Open New sign-ups to see it.",
                    f"signup:new:{user_id}",
                )
        return status

    def _existing(
        self,
        state: SqliteState,
        s: SignupSettings,
        user: User,
        name: str,
        password_hash: str,
        timezone: str | None = None,
    ) -> None:
        """The address has an account. An unconfirmed self-service account
        takes this sign-up's name and password and gets a fresh link; any
        other gets S3 (already registered).

        Nobody has proved the mailbox of an unconfirmed account, so the
        newest sign-up wins: someone who claimed the address first can't
        keep the account once its owner signs up (pre-hijacking, review M3).
        The old links die with it, and any second factor is cleared."""
        if not self.mailer.available or user.email is None:
            return
        if not self._limits(state, s).address_allows(user.email):
            return
        with state.transaction():
            if (
                user.needs_email_confirm
                and user.last_login_at is None
                and not user.deleted
                and user.status == "active"
            ):
                actor = f"user:{user.id}"
                # No security notice: nobody has proved this mailbox, and the
                # fresh link below is the message.
                self._auth.set_password_after_reset(
                    state, user.id, password_hash, actor=actor, notice=False
                )
                state.execute(
                    "UPDATE users SET display_name = ?, totp_secret_enc = NULL,"
                    " mfa_enrolled_at = NULL, totp_last_step = NULL,"
                    " mfa_failures = 0, mfa_locked_at = NULL WHERE id = ?",
                    [name, user.id],
                )
                if timezone:
                    state.execute(
                        "UPDATE users SET timezone = ?, timezone_set_at = ? WHERE id = ?",
                        [timezone, _iso(self._now()), user.id],
                    )
                state.execute("DELETE FROM recovery_codes WHERE user_id = ?", [user.id])
                AuditLog(state).record(actor, "signup.replaced", "user", user.id)
                self._send_verify(state, s, user.id, user.email, name)
                return
            email = mails.already_registered_email(
                self.mailer.link(SIGN_IN_PATH), self.mailer.link(FORGOT_PATH)
            )
            self._queue(state, user.id, user.email, email)

    def _send_verify(
        self, state: SqliteState, s: SignupSettings, user_id: str, address: str, name: str
    ) -> None:
        token = self._tokens(state).issue(
            user_id, "verify_email", timedelta(hours=s.verify_link_hours)
        )
        email = mails.verify_email(name, self.mailer.link(VERIFY_PATH + token), s.verify_link_hours)
        self._queue(state, user_id, address, email)

    def _queue(
        self, state: SqliteState, user_id: str | None, address: str, email: mails.AccountEmail
    ) -> None:
        self.mailer.queue(state, user_id=user_id, to=address, email=email)
        self._limits(state, self._settings()).record("email_send", email=address)
        AuditLog(state).record(
            SYSTEM,
            "signup.email_sent",
            "user",
            user_id,
            details={"purpose": email.purpose},
        )

    def _request_approval(
        self, state: SqliteState, s: SignupSettings, user_id: str, name: str, reason: str
    ) -> None:
        AuditLog(state).record(
            SYSTEM, "signup.approval_requested", "user", user_id, details={"reason": reason}
        )
        self._notify(
            state,
            f"New account waits for approval: {name}",
            "Open New sign-ups to approve or delete it.",
            f"signup:approval:{user_id}",
        )
        if reason == "cap":
            day = self._now().date().isoformat()
            self._notify(
                state,
                f"More than {s.max_new_accounts_per_day} accounts today",
                "New ones wait for approval.",
                f"signup:surge:{day}",
            )

    def _alert_surge(self, state: SqliteState, s: SignupSettings, now: datetime) -> None:
        """One high alert to admins the moment self-service sign-ups in the
        last 24 hours pass ``alert_per_day`` (REQ-ACCT-REG-14). Abuse
        monitoring only: nothing is refused or held."""
        if s.alert_per_day is None:
            return
        since = _iso(now - timedelta(hours=24))
        [row] = state.sql(
            "SELECT COUNT(*) AS n FROM users WHERE origin = 'self' AND created_at > ?", [since]
        )
        if int(row["n"]) != s.alert_per_day + 1:
            return
        self._notify(
            state,
            f"More than {s.alert_per_day} sign-ups in 24 hours",
            "That is more than usual. Open New sign-ups to check them.",
            f"signup:alert:{now.date().isoformat()}",
            urgency="high",
            level="warning",
        )

    def _notify(
        self,
        state: SqliteState,
        title: str,
        body: str,
        key: str,
        *,
        urgency: Literal["low", "normal", "high"] = "normal",
        level: Literal["info", "warning"] = "info",
    ) -> None:
        try:
            self._publish(
                state,
                Event(
                    category="system",
                    title=title,
                    body=body,
                    audience=Audience.admins(),
                    level=level,
                    urgency=urgency,
                    dedupe_key=key,
                    deep_link=SIGNUPS_LINK,
                ),
            )
        except Exception as exc:  # a notification never blocks a sign-up
            _log.error("signup.notify_failed", error_type=type(exc).__name__)

    def _blocked(self, state: SqliteState, reason: str, ip: str | None) -> None:
        """Keep the first refusal of an address for each reason in an hour,
        and at most :data:`BLOCKED_ROWS_PER_HOUR` in all. The log is never
        pruned and callers here are anonymous, so it holds that it happened,
        not each try. A repeat writes nothing and takes no write lock."""
        if self._on_record(state, reason, ip):
            return
        with state.transaction():
            if self._on_record(state, reason, ip):  # a parallel try was first
                return
            AuditLog(state).record(
                ANONYMOUS,
                "signup.blocked",
                "signup",
                None,
                details={"reason": reason},
                ip=ip,
                at=self._now(),
            )

    def _on_record(self, state: SqliteState, reason: str, ip: str | None) -> bool:
        """Whether a refusal needs no new audit row this hour."""
        recent = state.sql(
            "SELECT ip, details_json, created_at FROM audit_log WHERE action = 'signup.blocked'"
            " ORDER BY id DESC LIMIT ?",
            [BLOCKED_ROWS_PER_HOUR],
        )
        since = _iso(self._now() - timedelta(hours=1))
        rows = [r for r in recent if r["created_at"] > since]
        if len(rows) >= BLOCKED_ROWS_PER_HOUR:
            return True
        key = rate_key(ip)
        return any(
            rate_key(r["ip"]) == key and json.loads(r["details_json"]).get("reason") == reason
            for r in rows
        )

    @staticmethod
    def _by_email(state: SqliteState, address: str) -> User | None:
        try:
            return UserRepository(state).get_by_email(address)
        except NotFound:
            return None

    # ---- confirm and resend ----------------------------------------------------

    def confirm_email(self, token: str, *, ip: str | None = None) -> VerifyStatus:
        """Spend a confirmation link. Never opens a session."""
        s = self._settings()
        with self._state() as state, state.transaction():
            try:
                spent = self._tokens(state).spend(token, "verify_email")
            except LinkError as exc:
                raise LinkRefused(exc.code) from None
            try:
                user = UserRepository(state).get(spent.user_id)
            except NotFound:
                raise LinkRefused("link_invalid") from None
            if user.deleted or user.status != "active":
                raise LinkRefused("link_invalid")
            AuditLog(state).record(
                f"user:{user.id}", "signup.email_verified", "user", user.id, ip=ip
            )
            return self._mark_verified(state, s, user)

    def _mark_verified(self, state: SqliteState, s: SignupSettings, user: User) -> VerifyStatus:
        """The person proved the mailbox (a confirmation or a reset link).
        The one place that also starts the approval step, so no link can skip
        it (review H1). Call inside the caller's transaction."""
        first_time = user.email_verified_at is None
        state.execute(
            "UPDATE users SET email_verified_at = COALESCE(email_verified_at, ?) WHERE id = ?",
            [_iso(self._now()), user.id],
        )
        if (
            first_time
            and user.origin == "self"
            and user.approval is None
            and self.mode(s) != "open"
        ):
            state.execute(
                "UPDATE users SET approval = 'pending', approval_reason = 'mode' WHERE id = ?",
                [user.id],
            )
            self._request_approval(state, s, user.id, user.display_name, "mode")
            return "awaiting_approval"
        if user.approval == "pending":
            return "awaiting_approval"
        return "verified"

    def resend(self, email: str, *, ip: str | None = None) -> None:
        """A new confirmation link for an unconfirmed account. Answers the
        same for every address; 429 when the address or IP asked too often."""
        s = self._settings()
        address = normalize_email(email or "")
        with self._state() as state:
            limits = self._limits(state, s)
            limits.reserve(ip, "signup")
            # Past the address limit: the usual answer, nothing sent. Never a
            # 429, or a stranger could block someone's links (review L4).
            if not self.mailer.available or not limits.address_allows(address):
                limits.record("email_send", email=address)
                return
            user = self._by_email(state, address)
            if (
                user is None
                or not user.needs_email_confirm
                or user.deleted
                or user.status != "active"
            ):
                limits.record("email_send", email=address)
                return
            since = self._now() - timedelta(hours=1)
            if (
                self._tokens(state).issued_since(user.id, "verify_email", since)
                >= s.resend_per_hour
            ):
                # REQ-ACCT-REG-2: at most this many links an hour. The usual
                # answer, nothing sent (never a 429, review L4).
                limits.record("email_send", email=address)
                return
            with state.transaction():
                self._send_verify(state, s, user.id, address, user.display_name)

    def resend_for(self, principal: Principal, user_id: str, *, ip: str | None = None) -> None:
        """An admin sends a person a new confirmation link (REQ-ACCT-PPL-10).
        The same limit per address as the person's own requests, said
        plainly here: an admin already sees the account."""
        require(principal, Permission.USERS_SUPPORT)
        s = self._settings()
        if not self.mailer.available:
            raise EmailUnavailable("this server can't send email; set up SMTP and the public URL")
        with self._state() as state:
            user = self._get(state, user_id)
            if not user.needs_email_confirm or user.email is None or user.status != "active":
                raise ConflictError("this account has no email waiting to be confirmed")
            if not self._limits(state, s).address_allows(user.email):
                raise RateLimitedError(
                    "this address got several emails already; try again later", retry_after=3600
                )
            with state.transaction():
                self._send_verify(state, s, user.id, user.email, user.display_name)
                AuditLog(state).record(
                    principal.actor, "people.confirmation_email", "user", user.id, ip=ip
                )

    # ---- invites (REQ-UX-HELP-8) ---------------------------------------------------

    def invite(
        self,
        principal: Principal,
        *,
        email: str,
        display_name: str,
        role: Role,
        ip: str | None = None,
    ) -> Invite:
        """An admin adds a person with a one-time link instead of a
        password, so nobody but the person ever knows one."""
        require(principal, Permission.USERS_MANAGE)
        with self._state() as state, state.transaction():
            person = self._auth.add_person(
                state, principal.actor, email=email, display_name=display_name, role=role
            )
            return self._send_invite(state, principal, person, ip=ip)

    def invite_again(self, principal: Principal, user_id: str, *, ip: str | None = None) -> Invite:
        """A new link for a person who has not used theirs. The older link
        stops working."""
        require(principal, Permission.USERS_MANAGE)
        person = self._auth.sign_in_info_for(user_id)
        if not person.invited:
            raise ConflictError("this account has no invite waiting")
        with self._state() as state, state.transaction():
            address = person.user.email or ""
            if self.mailer.available and not self._limits(state, self._settings()).address_allows(
                address
            ):
                raise RateLimitedError(
                    "this address got several emails already; try again later", retry_after=3600
                )
            return self._send_invite(state, principal, person, ip=ip)

    def _send_invite(
        self, state: SqliteState, principal: Principal, person: UserAuthInfo, *, ip: str | None
    ) -> Invite:
        s = self._settings()
        user = person.user
        token = self._tokens(state).issue(user.id, "invite", timedelta(hours=s.invite_link_hours))
        link = self.mailer.link(INVITE_PATH + token)
        emailed = self.mailer.available and user.email is not None
        if emailed:
            assert user.email is not None
            self._queue(
                state,
                user.id,
                user.email,
                mails.invite_email(user.display_name, link, s.invite_link_hours),
            )
        AuditLog(state).record(
            principal.actor,
            "auth.invite.create",
            "user",
            user.id,
            details={"emailed": emailed},
            ip=ip,
        )
        return Invite(
            person=person,
            emailed=emailed,
            url=None if emailed else link,
            expires_at=_iso(self._now() + timedelta(hours=s.invite_link_hours)),
        )

    def accept_invite(self, token: str, password: str, *, ip: str | None = None) -> None:
        """Spend an invite and set the person's first password. It opens no
        session: the sign-in that follows sets up the second factor."""
        with self._state() as state:
            # The password is checked first, so a refused one keeps the link.
            user_id = self._token_owner(state, token, "invite")
            if user_id is None:
                raise LinkRefused("link_invalid")
            user = UserRepository(state).get(user_id)
            new_hash = self._auth.hash_new_password(
                password, email=user.email, name=user.display_name
            )
            with state.transaction():
                try:
                    self._tokens(state).spend(token, "invite")
                except LinkError as exc:
                    raise LinkRefused(exc.code) from None
                # Read again under the write lock: a password set meanwhile
                # must not be replaced by an old link.
                [row] = state.sql(
                    "SELECT password_hash, status, deleted_at FROM users WHERE id = ?", [user_id]
                )
                if (
                    row["password_hash"] is not None
                    or row["status"] != "active"
                    or row["deleted_at"] is not None
                ):
                    raise LinkRefused("link_invalid")
                self._auth.set_first_password(state, user_id, new_hash, ip=ip)

    # ---- password reset ----------------------------------------------------------

    def forgot_password(self, email: str, *, ip: str | None = None) -> None:
        if not self.mailer.available:
            raise EmailUnavailable()
        s = self._settings()
        address = normalize_email(email or "")
        with self._state() as state:
            limits = self._limits(state, s)
            limits.reserve(ip, "reset_request")
            user = self._by_email(state, address)
            if (
                user is None
                or user.deleted
                or user.status != "active"
                or user.kind != "human"
                or not limits.address_allows(address)
            ):
                limits.record("email_send", email=address)
                return
            with state.transaction():
                token = self._tokens(state).issue(
                    user.id, "reset_password", timedelta(minutes=s.reset_link_minutes)
                )
                AuditLog(state).record(
                    ANONYMOUS, "auth.password.reset_requested", "user", user.id, ip=ip
                )
                self._queue(
                    state,
                    user.id,
                    address,
                    mails.reset_email(self.mailer.link(RESET_PATH + token), s.reset_link_minutes),
                )

    def reset_password(
        self,
        token: str,
        password: str,
        *,
        code: str | None = None,
        recovery_code: str | None = None,
        ip: str | None = None,
    ) -> None:
        """Spend a reset link and set the new password. Signs out every
        session, revokes every API token and drops the Telegram link. The
        second factor stays, and an account that has one must also send a
        code or a recovery code (REQ-ACCT-REG-8): a reset link alone never
        opens the account."""
        with self._state() as state:
            # Check the password and the second factor before the link is
            # spent, so a refused try doesn't use up the link.
            row = self._token_owner(state, token)
            if row is None:
                raise LinkRefused("link_invalid")
            user = UserRepository(state).get(row)
            new_hash = self._auth.hash_new_password(
                password, email=user.email, name=user.display_name
            )
            self._auth.check_reset_factor(user.id, code=code, recovery_code=recovery_code, ip=ip)
            with state.transaction():
                try:
                    spent = self._tokens(state).spend(token, "reset_password")
                except LinkError as exc:
                    raise LinkRefused(exc.code) from None
                if spent.user_id != user.id or user.deleted or user.status != "active":
                    raise LinkRefused("link_invalid")
                actor = f"user:{user.id}"
                self._auth.set_password_after_reset(state, user.id, new_hash, actor=actor)
                AuditLog(state).record(actor, "auth.password.reset_done", "user", user.id, ip=ip)
                if user.origin == "self":
                    # The link proved the person reads this mailbox; approval
                    # mode still applies (review H1).
                    self._mark_verified(state, self._settings(), user)

    def _token_owner(
        self, state: SqliteState, token: str, purpose: Purpose = "reset_password"
    ) -> str | None:
        from stonks.signup.tokens import TOKEN_MAX, token_hash

        if not token or len(token) > TOKEN_MAX:
            return None
        rows = state.sql(
            "SELECT user_id, used_at, revoked_at, expires_at FROM account_tokens"
            " WHERE token_hash = ? AND purpose = ?",
            [token_hash(token), purpose],
        )
        if not rows:
            return None
        if rows[0]["used_at"] is not None:
            raise LinkRefused("link_used")
        if rows[0]["revoked_at"] is not None or self._now() >= datetime.fromisoformat(
            rows[0]["expires_at"]
        ):
            return None
        return rows[0]["user_id"]

    # ---- lost second factor (REQ-ACCT-REG-15) ------------------------------------

    def request_mfa_recovery(self, info: SessionInfo, *, ip: str | None = None) -> None:
        """From the code screen (a session past the password): mail a link
        that confirms the request. Only for self-registered accounts with a
        second factor; an admin-made account asks its admin (MFA-7)."""
        if not info.pending:
            raise ConflictError("you are signed in; set up a new authenticator in your profile")
        with self._state() as state:
            self._mail_recovery(state, info.user.id, ip=ip)

    def request_mfa_recovery_by_link(self, token: str, *, ip: str | None = None) -> None:
        """The same request from the reset page, for a person who lost the
        password too (REQ-ACCT-REG-8). The reset link stands in for the
        password and stays unspent. Once the wait is over, a new reset link
        sets the password without a code."""
        with self._state() as state:
            user_id = self._token_owner(state, token)
            if user_id is None:
                raise LinkRefused("link_invalid")
            self._mail_recovery(state, user_id, ip=ip)

    def _mail_recovery(self, state: SqliteState, user_id: str, *, ip: str | None) -> None:
        if not self.mailer.available:
            raise EmailUnavailable()
        s = self._settings()
        user = UserRepository(state).get(user_id)
        if user.deleted or user.status != "active":
            raise LinkRefused("link_invalid")
        enrolled = state.sql("SELECT mfa_enrolled_at FROM users WHERE id = ?", [user.id])[0][
            "mfa_enrolled_at"
        ]
        if user.origin != "self" or enrolled is None or not user.email:
            raise ConflictError("ask an admin to reset two-step sign-in for this account")
        limits = self._limits(state, s)
        limits.reserve(ip, "reset_request")
        if (
            not limits.address_allows(user.email)
            or self._tokens(state).issued_since(
                user.id, "mfa_recovery", self._now() - timedelta(hours=1)
            )
            >= s.resend_per_hour
        ):
            limits.record("email_send", email=user.email)
            return
        with state.transaction():
            token = self._tokens(state).issue(
                user.id, "mfa_recovery", timedelta(hours=s.recovery_link_hours)
            )
            AuditLog(state).record(
                f"user:{user.id}", "auth.mfa.recovery_requested", "user", user.id, ip=ip
            )
            self._queue(
                state,
                user.id,
                user.email,
                mails.recovery_email(
                    self.mailer.link(RECOVERY_PATH + token),
                    s.recovery_link_hours,
                    s.recovery_wait_hours,
                ),
            )

    def confirm_mfa_recovery(self, token: str, *, ip: str | None = None) -> str:
        """Spend the link: the reset waits ``recovery_wait_hours`` and the
        account is told on every channel. Returns when it takes effect."""
        s = self._settings()
        with self._state() as state, state.transaction():
            try:
                spent = self._tokens(state).spend(token, "mfa_recovery")
            except LinkError as exc:
                raise LinkRefused(exc.code) from None
            user = UserRepository(state).get(spent.user_id)
            if user.deleted or user.status != "active":
                raise LinkRefused("link_invalid")
            now = self._now()
            request = RecoveryRequests(state).start(
                user.id, now=now, due=now + timedelta(hours=s.recovery_wait_hours)
            )
            AuditLog(state).record(
                f"user:{user.id}",
                "auth.mfa.recovery_confirmed",
                "user",
                user.id,
                details={"due_at": request.due_at},
                ip=ip,
            )
            self._tell_owner(
                state,
                user,
                "A reset of your two-step sign-in was asked",
                f"It happens at the first sign-in after {request.due_at[:16].replace('T', ' ')}"
                " UTC. Not you? Sign in, cancel it in your profile and change your password.",
                f"mfa-recovery:{request.id}",
            )
            return request.due_at

    def mfa_recovery_due(self, principal: Principal) -> str | None:
        """When the waiting request of the caller takes effect, or None."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state:
            current = RecoveryRequests(state).open(principal.user_id)
        return current.due_at if current else None

    def cancel_mfa_recovery(self, principal: Principal, *, ip: str | None = None) -> bool:
        """Cancel the waiting request. ``account.self`` needs a signed-in
        browser session: whoever signs in with the second factor is the
        owner."""
        require(principal, Permission.ACCOUNT_SELF)
        with self._state() as state, state.transaction():
            done = RecoveryRequests(state).cancel(
                principal.user_id, actor=principal.actor, now=self._now()
            )
            if done:
                AuditLog(state).record(
                    principal.actor,
                    "auth.mfa.recovery_cancelled",
                    "user",
                    principal.user_id,
                    ip=ip,
                )
        return done

    def _tell_owner(self, state: SqliteState, user: User, title: str, body: str, key: str) -> None:
        """Every channel: a security email (whatever the alert settings say)
        and a high-urgency notice to the feed, push and Telegram."""
        mailed = queue_security_email(
            self.mailer, state, user.id, title, body, PROFILE_SECURITY_PATH
        )
        try:
            self._publish(
                state,
                Event(
                    category="system",
                    level="warning",
                    urgency="high",
                    title=title,
                    body=body,
                    audience=Audience.users(user.id),
                    dedupe_key=key,
                    deep_link=PROFILE_SECURITY_PATH,
                    skip_channels=("email",) if mailed else (),
                ),
            )
        except Exception as exc:  # the notice never undoes the request
            _log.error("signup.recovery_notify_failed", error_type=type(exc).__name__)

    # ---- admin -----------------------------------------------------------------

    def list_signups(
        self, principal: Principal, *, pending_only: bool = False, ip: str | None = None
    ) -> list[UserAuthInfo]:
        """Self-service accounts, pending approvals first, then newest.
        Every read is audited (REQ-ACCT-TEN-7)."""
        require(principal, Permission.USERS_READ)
        where = "origin = 'self' AND kind = 'human'"
        if pending_only:
            where += " AND approval = 'pending'"
        with self._state() as state:
            rows = state.sql(
                f"SELECT * FROM users WHERE {where}"
                " ORDER BY CASE WHEN approval = 'pending' THEN 0 ELSE 1 END, created_at DESC, id"
            )
            ips = {
                r["target_id"]: r["ip"]
                for r in state.sql(
                    "SELECT target_id, ip FROM audit_log WHERE action = 'signup.created'"
                    " AND target_kind = 'user'"
                )
            }
            geo = self._country()
            out = [
                replace(
                    info,
                    signup_place=describe_place(ips[info.user.id]) if info.user.id in ips else None,
                    signup_country=geo.country(ips.get(info.user.id)),
                )
                for info in self._auth.sign_in_info(state, [User.from_row(r) for r in rows])
            ]
            AuditLog(state).record_admin_read(
                principal.actor, "signups", details={"count": len(out)}, ip=ip
            )
        return out

    def pending_count(self, principal: Principal) -> int:
        require(principal, Permission.USERS_READ)
        with self._state() as state:
            row = state.sql(
                "SELECT COUNT(*) AS n FROM users WHERE approval = 'pending' AND deleted_at IS NULL"
            )
        return int(row[0]["n"])

    def approve(self, principal: Principal, user_id: str, *, ip: str | None = None) -> User:
        require(principal, Permission.USERS_MANAGE)
        return self._approve(principal.actor, user_id, ip=ip)

    def approve_from_shell(self, email: str, *, actor: str = "service:cli") -> User:
        with self._state() as state:
            user = self._by_email(state, normalize_email(email or ""))
        if user is None:
            raise NotFoundError("no user with that email")
        return self._approve(actor, user.id)

    def _approve(self, actor: str, user_id: str, *, ip: str | None = None) -> User:
        with self._state() as state, state.transaction():
            user = self._get(state, user_id)
            if user.approval != "pending":
                raise ConflictError("this account is not waiting for approval")
            state.execute(
                "UPDATE users SET approval = 'approved', approved_by = ?, approved_at = ?"
                " WHERE id = ?",
                [actor.removeprefix("user:"), _iso(self._now()), user_id],
            )
            AuditLog(state).record(actor, "signup.approved", "user", user_id, ip=ip)
            if self.mailer.available and user.email:
                self._queue(
                    state,
                    user_id,
                    user.email,
                    mails.approved_email(user.display_name, self.mailer.link(SIGN_IN_PATH)),
                )
            return UserRepository(state).get(user_id)

    def delete_account(
        self, principal: Principal, user_id: str, *, reason: str, ip: str | None = None
    ) -> Literal["purged", "erased"]:
        """Admin delete, with a reason kept in the audit row
        (REQ-BOOKS-SEC-4): an account that never signed in and still waits
        (unconfirmed or pending) is removed; any other is erased
        (:class:`~stonks.accounts.erasure.AccountErasure`)."""
        require(principal, Permission.USERS_MANAGE)
        return self._delete(principal.actor, user_id, reason=reason, ip=ip, by="admin")

    def delete_from_shell(self, email: str, *, reason: str, actor: str = "service:cli") -> str:
        with self._state() as state:
            user = self._by_email(state, normalize_email(email or ""))
        if user is None:
            raise NotFoundError("no user with that email")
        return self._delete(actor, user.id, reason=reason, ip=None, by="admin")

    def _delete(
        self,
        actor: str,
        user_id: str,
        *,
        reason: str,
        ip: str | None,
        by: Literal["self", "admin"],
    ) -> Literal["purged", "erased"]:
        from stonks.accounts.erasure import AccountErasure

        reason = (reason or "").strip()
        if not reason:
            raise ValidationError("give a reason for deleting this account")
        with self._state() as state:
            user = self._get(state, user_id)
            if self._purgeable(user):
                with state.transaction():
                    self._purge(state, user, actor=actor, reason="admin", ip=ip, note=reason)
                return "purged"
            if by == "admin" and user.status == "active" and not user.deleted:
                # REQ-ACCT-ID-12: an admin deletes an account someone used
                # only after disabling it, so a delete is never one slip.
                raise ConflictError("disable the account first, then delete it")
            folder = self._data_dir() if self._data_dir is not None else None
            AccountErasure(state, clock=self._clock, data_dir=folder, mailer=self.mailer).erase(
                user_id, actor=actor, by=by, ip=ip, reason=reason
            )
            return "erased"

    @staticmethod
    def _purgeable(user: User) -> bool:
        waiting = user.approval == "pending" or (
            user.email_verified_at is None and user.approval is None
        )
        return user.origin == "self" and user.last_login_at is None and waiting

    def _purge(
        self,
        state: SqliteState,
        user: User,
        *,
        actor: str,
        reason: str,
        ip: str | None = None,
        note: str | None = None,
    ) -> None:
        """Remove a never used account with everything that names it, in the
        caller's transaction. The consents and the audit log stay."""
        ctx = EraseContext(state, user.id, now=_iso(self._now()), actor=actor)
        for hook in account_hooks():
            hook.discard(ctx)
        state.execute("DELETE FROM users WHERE id = ?", [user.id])
        details = {"reason": reason} | ({"note": note} if note else {})
        AuditLog(state).record(actor, "signup.purged", "user", user.id, details=details, ip=ip)

    def purge_unverified(self, *, actor: str = "service:scheduler") -> dict[str, int]:
        """Delete self-service accounts never confirmed within
        ``unverified_days`` (the daily ``account_cleanup`` job), each in its
        own transaction. One that fails is logged and stays for the next
        run."""
        s = self._settings()
        waiting = (
            "origin = 'self' AND email_verified_at IS NULL"
            " AND approval IS NULL AND last_login_at IS NULL AND deleted_at IS NULL"
            " AND created_at < ?"
        )
        cutoff = _iso(self._now() - timedelta(days=s.unverified_days))
        purged = failed = 0
        with self._state() as state:
            for found in state.sql(f"SELECT id FROM users WHERE {waiting}", [cutoff]):
                user_id = found["id"]
                try:
                    with state.transaction():
                        # Asked again inside the write lock: the person may
                        # have just confirmed.
                        rows = state.sql(
                            f"SELECT * FROM users WHERE id = ? AND {waiting}", [user_id, cutoff]
                        )
                        if not rows:
                            continue
                        user = User.from_row(rows[0])
                        self._purge(state, user, actor=actor, reason="unverified")
                    purged += 1
                except Exception as exc:  # one account never stops the others
                    failed += 1
                    _log.error(
                        "signup.purge_failed", user_id=user_id, error_type=type(exc).__name__
                    )
        return {"purged": purged, "failed": failed}

    @staticmethod
    def _get(state: SqliteState, user_id: str) -> User:
        try:
            user = UserRepository(state).get(user_id)
        except NotFound:
            raise NotFoundError("this account no longer exists") from None
        if user.kind != "human":
            raise NotFoundError("this account no longer exists")
        return user


def signup_row_dict(row: UserAuthInfo) -> dict[str, Any]:
    u = row.user
    return {
        "id": u.id,
        "email": u.email,
        "display_name": u.display_name,
        "role": u.role.value,
        "status": u.status,
        "origin": u.origin,
        "email_verified_at": u.email_verified_at,
        "approval": u.approval,
        "created_at": u.created_at,
        "last_login_at": u.last_login_at,
        "deleted_at": u.deleted_at,
        "mfa_enrolled": row.mfa_enrolled,
    }
