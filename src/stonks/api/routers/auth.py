"""Sign-in, second factor, API tokens and user administration.

Two routers:

- :data:`public_router` needs no principal: ``login`` opens a pending
  session, the second-factor routes work on that session cookie (pending or
  full) and ``logout`` ends it. They are the only way to turn a password
  into a principal.
- :data:`router` is mounted behind :func:`stonks.api.deps.require_token`:
  every route needs a principal, even reads on loopback.

The session cookie is ``HttpOnly; Secure; SameSite=Lax``. The CSRF token
comes back in the body and in a readable CSRF cookie (names and the
``__Host-`` prefix: :mod:`stonks.api.cookies`); send it as
``X-CSRF-Token`` on every unsafe request made with the cookie.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import BaseModel, ConfigDict, Field, field_validator

from stonks.accounts import Role
from stonks.accounts.models import UiLanguage
from stonks.api.cookies import clear_session_cookies, set_session_cookies
from stonks.api.deps import (
    SHOWN_ONCE,
    AuthDep,
    PageDep,
    PrincipalDep,
    ServicesDep,
    SessionDep,
    client_ip,
    get_api_config,
    get_signup,
    needs,
    reads_open,
    require_permission,
    session_token,
)
from stonks.api.errors import PROBLEM_RESPONSES, ProblemDetails
from stonks.api.mounts import Mount
from stonks.api.routers.access_requests import AccessRequestView, access_request_view
from stonks.api.safe_json import SafeJSONRoute
from stonks.app.errors import ValidationError
from stonks.app.pagination import Page, page_of
from stonks.app.real_money import RealMoneyView
from stonks.app.serialize import UtcText
from stonks.auth import (
    ApiScope,
    ApiTokenInfo,
    AuthService,
    NotAuthenticated,
    PasskeyInfo,
    Permission,
    RelyingParty,
    UserAuthInfo,
)
from stonks.auth.principal import Principal
from stonks.auth.service import TOKEN_MAX_DAYS, SessionListing
from stonks.quotas.settings import QUOTA_KINDS
from stonks.signup.legal import legal_text
from stonks.signup.service import Invite, SignupService
from stonks.signup.tokens import TOKEN_MAX

_RESPONSES = {
    **PROBLEM_RESPONSES,
    403: {"model": ProblemDetails, "description": "Forbidden"},
    429: {"model": ProblemDetails, "description": "Too Many Requests"},
}

public_router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/auth", tags=["auth"], responses=_RESPONSES
)
router = APIRouter(
    route_class=SafeJSONRoute, prefix="/api/auth", tags=["auth"], responses=_RESPONSES
)


# ---- models ---------------------------------------------------------------------


class _Secret(BaseModel):
    model_config = ConfigDict(hide_input_in_errors=True)


class LoginRequest(_Secret):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=1024)


class LoginView(BaseModel):
    user_id: str
    display_name: str
    #: ``enrol``: set up the authenticator app (first login). ``verify``: send a code.
    next_step: Literal["enrol", "verify"]
    csrf_token: str
    #: A passkey (or phone biometrics) can finish this sign-in.
    passkey: bool = False
    #: The account is to be deleted at this time, because its owner asked.
    #: Finishing the sign-in keeps it, so ask the person before going on.
    deletion_due_at: UtcText | None = None


class EnrolStartView(BaseModel):
    secret: str
    otpauth_uri: str


class MfaCodeRequest(_Secret):
    code: str | None = Field(default=None, max_length=16)
    recovery_code: str | None = Field(default=None, max_length=64)


class MfaView(BaseModel):
    method: Literal["totp", "recovery_code", "passkey"]
    #: A new CSRF token when the sign-in completed (the session was replaced).
    csrf_token: str | None = None
    #: The ten recovery codes, only right after enrolment. Shown once.
    recovery_codes: list[str] | None = None
    recovery_codes_left: int


class PasskeyOptionsView(BaseModel):
    """WebAuthn options for ``navigator.credentials.create`` or ``get``
    (the JSON form, binary fields as base64url)."""

    options: dict[str, Any]


class PasskeyAnswerRequest(_Secret):
    #: The browser's ``PublicKeyCredential`` as JSON (``toJSON()``).
    credential: dict[str, Any]


class PasskeyAddRequest(PasskeyAnswerRequest):
    name: str = Field(min_length=1, max_length=60)


class PasskeyView(BaseModel):
    id: str
    name: str
    #: Synced by the phone or password manager, so it survives a new phone.
    backed_up: bool
    created_at: UtcText
    last_used_at: UtcText | None


def _passkey_view(info: PasskeyInfo) -> PasskeyView:
    return PasskeyView(
        id=info.id,
        name=info.name,
        backed_up=info.backed_up,
        created_at=info.created_at,
        last_used_at=info.last_used_at,
    )


def _relying_party(request: Request, auth: AuthService) -> RelyingParty:
    """The site a passkey belongs to, from the browser's ``Origin``."""
    settings = auth.settings
    rp = RelyingParty.for_origin(
        request.headers.get("origin"),
        rp_id=settings.passkey_rp_id,
        name=settings.passkey_rp_name,
        origins=tuple(settings.passkey_origins),
        host=request.url.hostname,
    )
    if rp is None:
        raise ValidationError(
            "passkeys work only from the Stonks site itself over https (or on localhost)"
        )
    return rp


class MeView(BaseModel):
    user_id: str
    email: str | None
    display_name: str
    role: Role
    via: Literal["session", "token", "legacy", "cli", "scheduler", "assistant", "telegram"]
    scopes: list[ApiScope]
    mfa_enrolled: bool
    #: Second factor verified recently enough for sensitive actions.
    mfa_fresh: bool
    #: Passkeys the person added; the console offers them for step-up.
    passkeys: int = 0
    #: MCP tool groups this credential may use; null means every group.
    toolsets: list[str] | None = None
    #: A browser session ends after this long without a request; the console
    #: warns 2 minutes before (REQ-UX-A11Y-9). Null for tokens.
    idle_sign_out_seconds: int | None = None
    #: The console language kept on the account; null follows the browser.
    language: UiLanguage | None = None
    #: The region format for figures and dates kept on the account (a BCP 47
    #: tag such as ``de-DE``); null follows the browser (REQ-QUAL-I18N-4).
    number_locale: str | None = None
    #: Signed in with the first password an admin set: nothing else opens
    #: until the person chooses their own (``POST /api/auth/password``).
    password_change_due: bool = False
    #: The IANA time zone on the account; null until one is set (then times
    #: follow the browser, and messages use UTC).
    timezone: str | None = None
    #: Your last request for trader access and its answer; null: never asked
    #: (REQ-UX-ROLE-10).
    access_request: AccessRequestView | None = None


class MeUpdateRequest(BaseModel):
    #: Your name as others see it, 1 to 100 characters.
    display_name: str = Field(min_length=1, max_length=100)


class EmailChangeRequest(BaseModel):
    #: The person's new sign-in email.
    email: str = Field(min_length=3, max_length=320)


class LanguageRequest(BaseModel):
    #: ``en`` or ``el``; null goes back to the browser's language.
    language: UiLanguage | None


class LanguageView(BaseModel):
    language: UiLanguage | None


class FormatRequest(BaseModel):
    #: A BCP 47 tag such as ``de-DE``; null goes back to the browser's.
    number_locale: str | None = Field(max_length=64)


class FormatView(BaseModel):
    number_locale: str | None


class TimezoneRequest(BaseModel):
    #: An IANA name, such as ``Europe/Athens``.
    timezone: str = Field(min_length=1, max_length=64)
    #: True: only fill in an account that has no time zone yet (the console
    #: sends the browser's once). Another choice stays.
    only_if_unset: bool = False


class TimezoneView(BaseModel):
    #: The zone the account holds now.
    timezone: str


class AuthCheck(BaseModel):
    authenticated: Literal[True] = True


class PasswordChangeRequest(_Secret):
    current_password: str = Field(min_length=1, max_length=1024)
    new_password: str = Field(min_length=1, max_length=1024)


class RecoveryCodesView(BaseModel):
    recovery_codes: list[str]


class TokenCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scopes: list[ApiScope] = Field(min_length=1)
    #: Days until the token stops working: 365 by default and at most; a
    #: token that never expires is not allowed (REQ-API-AUTH-9).
    expires_in_days: int = Field(default=TOKEN_MAX_DAYS, ge=1, le=TOKEN_MAX_DAYS)
    #: MCP tool groups the token may use (``GET /api/auth/toolsets``); null
    #: means every group.
    toolsets: list[str] | None = Field(default=None, min_length=1, max_length=64)

    @field_validator("toolsets")
    @classmethod
    def _known_toolsets(cls, value: list[str] | None) -> list[str] | None:
        if value is None:
            return None
        # Imported here: the tool modules load the MCP SDK, which the API
        # never needs at start-up (performance plan row 4).
        from stonks.mcp.toolsets import unknown_toolsets

        unknown = unknown_toolsets(value)
        if unknown:
            raise ValueError(f"unknown MCP toolsets: {', '.join(unknown)}")
        return sorted(set(value))


class TokenView(BaseModel):
    id: str
    name: str
    scopes: list[ApiScope]
    created_at: UtcText
    last_used_at: UtcText | None
    expires_at: UtcText | None
    revoked_at: UtcText | None
    #: MCP tool groups the token may use; null means every group.
    toolsets: list[str] | None = None
    #: It still works and was not used for 90 days: revoke it if you can.
    stale: bool = False


class TokenUseView(BaseModel):
    """One use of a token: a request, or a burst of them within a minute."""

    used_at: UtcText
    ip: str | None
    #: ``This computer``, ``Tailscale``, ``Home network`` or ``Internet``.
    place: str
    #: The part of the API: ``portfolio`` for ``/api/portfolio/...``.
    route_group: str


class ToolsetView(BaseModel):
    """One MCP tool group a token can be limited to."""

    name: str
    about: str


class TokenCreatedView(BaseModel):
    #: The whole token. Shown once; store it now.
    token: str
    info: TokenView


class UserView(BaseModel):
    """Identity and status only. Admins never see holdings here."""

    id: str
    email: str | None
    display_name: str
    role: Role
    status: Literal["active", "disabled"]
    mfa_enrolled: bool
    #: Too many wrong codes in a row: no code works until an admin resets
    #: the second factor.
    mfa_locked: bool = False
    #: Added with an invite link and not used it yet, so there is no password.
    invited: bool = False
    #: Working API tokens the person has not used for 90 days.
    stale_tokens: int = 0
    created_at: UtcText
    last_login_at: UtcText | None
    #: ``admin``: an admin or the shell made it. ``self``: sign-up.
    origin: Literal["admin", "self"] = "admin"
    #: When the person confirmed the email link (self-service accounts).
    email_verified_at: UtcText | None = None
    #: ``pending`` (waits for an admin), ``approved``, or null (none needed).
    approval: Literal["pending", "approved"] | None = None
    #: Set when the account was deleted (the row stays without personal data).
    deleted_at: UtcText | None = None
    #: The newest use of any of the person's API tokens.
    last_token_used_at: UtcText | None = None
    #: No sign-in and no token use for 90 days (``[auth] dormant_days``).
    dormant: bool = False
    #: Where a self-service account signed up from, in words (``Tailscale``,
    #: ``Home network``, ``Internet``).
    signup_place: str | None = None
    #: The ISO 3166-1 alpha-2 country of the sign-up IP, when the server has
    #: a geo-IP file (``[accounts] geoip_country_file``) that covers it.
    signup_country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")


class UserCreateRequest(_Secret):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=100)
    role: Role
    #: First password. The person replaces it at their first sign-in, before
    #: anything else opens. An invite link needs none (``POST /users/invite``).
    password: str = Field(min_length=1, max_length=1024)


class InviteRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    display_name: str = Field(min_length=1, max_length=100)
    role: Role


class InviteView(BaseModel):
    user: UserView
    #: True: the link was mailed to the person, and ``link`` is null.
    emailed: bool
    #: This server can't send email: the one-time link to pass on, shown
    #: once. A path (``/password/invite#t=...``) when no public address is set.
    link: str | None
    expires_at: UtcText


class InviteAcceptRequest(_Secret):
    token: str = Field(min_length=1, max_length=TOKEN_MAX)
    password: str = Field(min_length=1, max_length=1024)


class UserUpdateRequest(BaseModel):
    role: Role | None = None
    status: Literal["active", "disabled"] | None = None


class PasswordResetRequest(_Secret):
    new_password: str = Field(min_length=1, max_length=1024)


def _token_view(info: ApiTokenInfo) -> TokenView:
    return TokenView(
        id=info.id,
        name=info.name,
        scopes=list(info.scopes),
        created_at=info.created_at,
        last_used_at=info.last_used_at,
        expires_at=info.expires_at,
        revoked_at=info.revoked_at,
        toolsets=list(info.toolsets) if info.toolsets is not None else None,
        stale=info.stale,
    )


def _user_view(info: UserAuthInfo) -> UserView:
    u = info.user
    return UserView(
        id=u.id,
        email=u.email,
        display_name=u.display_name,
        role=u.role,
        status=u.status,
        mfa_enrolled=info.mfa_enrolled,
        mfa_locked=info.mfa_locked,
        invited=info.invited,
        stale_tokens=info.stale_tokens,
        created_at=u.created_at,
        last_login_at=u.last_login_at,
        origin=u.origin,
        email_verified_at=u.email_verified_at,
        approval=u.approval,
        deleted_at=u.deleted_at,
        last_token_used_at=info.last_token_used_at,
        dormant=info.dormant,
        signup_place=info.signup_place,
        signup_country=info.signup_country,
    )


# ---- open sign-up models -----------------------------------------------------------

SignupDep = Annotated[SignupService, Depends(get_signup)]
LegalKind = Literal["terms", "privacy", "risk"]


class CaptchaConfigView(BaseModel):
    #: ``none`` or ``turnstile``.
    provider: Literal["none", "turnstile"]
    #: The provider's public site key (empty when ``none``).
    site_key: str


class PasswordRulesView(BaseModel):
    min: int
    max: int


class LegalVersionsView(BaseModel):
    terms: int
    privacy: int
    risk: int


class SignupConfigView(BaseModel):
    """What the sign-up page needs before the person types anything."""

    mode: Literal["open", "approval", "closed"]
    #: False: no SMTP or public base URL. Sign-ups then wait for an admin
    #: and the forgot-password page says to ask an admin.
    email_available: bool
    captcha: CaptchaConfigView
    versions: LegalVersionsView
    password: PasswordRulesView
    #: Reads need no sign-in from here (the dev profile on this machine), so a
    #: console with nobody signed in opens instead of asking for a sign-in.
    reads_open: bool


class SignupRequest(_Secret):
    email: str = Field(min_length=1, max_length=320)
    #: What others see in Stonks. 1 to 80 characters after trimming.
    display_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=1024)
    #: The Terms and the Privacy notice.
    accept_terms: bool = False
    #: The risk notice.
    accept_risk: bool = False
    #: A field people never see. Filled means a bot (the answer stays the same).
    website: str | None = Field(default=None, max_length=500)
    #: The captcha widget's token, when a provider is on.
    captcha_token: str | None = Field(default=None, max_length=4096)
    #: The browser's IANA time zone. An unknown one is ignored.
    timezone: str | None = Field(default=None, max_length=64)


class SignupAcceptedView(BaseModel):
    """``check_email``: we sent a link (when the address is new).
    ``awaiting_approval``: an admin reviews the account first."""

    status: Literal["check_email", "awaiting_approval"]


class TokenRequest(_Secret):
    token: str = Field(min_length=1, max_length=TOKEN_MAX)


class VerifyView(BaseModel):
    status: Literal["verified", "awaiting_approval"]


class EmailRequest(BaseModel):
    email: str = Field(min_length=1, max_length=320)


class AcceptedView(BaseModel):
    accepted: Literal[True] = True


class PasswordResetByLinkRequest(_Secret):
    token: str = Field(min_length=1, max_length=TOKEN_MAX)
    password: str = Field(min_length=1, max_length=1024)
    #: A code from the authenticator app, when the account has one.
    code: str | None = Field(default=None, max_length=16)
    #: Or a recovery code instead.
    recovery_code: str | None = Field(default=None, max_length=64)


class MfaRecoveryView(BaseModel):
    """A request to reset a lost second factor (REQ-ACCT-REG-15)."""

    #: When the reset takes effect (the first sign-in after it), or null
    #: when nothing waits.
    due_at: UtcText | None = None


class LegalDocumentView(BaseModel):
    kind: LegalKind
    version: int
    #: Markdown.
    text: str


class ContactView(BaseModel):
    """Who to write to about this Stonks."""

    #: The address an admin set, or null when none is set.
    email: str | None


class ConsentView(BaseModel):
    kind: LegalKind
    #: The current version.
    version: int
    #: The newest version the person accepted, or null.
    accepted_version: int | None
    accepted_at: UtcText | None
    #: True when the current version still needs accepting.
    due: bool


class ConsentAcceptRequest(BaseModel):
    kinds: list[LegalKind] = Field(min_length=1, max_length=3)


class SignupsPendingView(BaseModel):
    count: int


class UserDeletedView(BaseModel):
    """``purged``: an account that never signed in was removed. ``erased``:
    its personal data was deleted and the row kept without it."""

    result: Literal["purged", "erased"]


class QuotaOverridesView(BaseModel):
    """Per-person quota overrides. A kind left out uses the default; null
    means no limit; 0 allows none."""

    overrides: dict[str, int | None]

    @field_validator("overrides")
    @classmethod
    def _kinds(cls, value: dict[str, int | None]) -> dict[str, int | None]:
        unknown = sorted(set(value) - set(QUOTA_KINDS))
        if unknown:
            raise ValueError(f"unknown quotas: {', '.join(unknown)}")
        for kind, limit in value.items():
            if limit is not None and limit < 0:
                raise ValueError(f"{kind} must be 0 or more, or null")
        return value


# ---- sign-in (no principal yet) ---------------------------------------------------


@public_router.post(
    "/login",
    response_model=LoginView,
    operation_id="login",
    dependencies=[*needs(Permission.SIGN_IN), SHOWN_ONCE],
)
def login(body: LoginRequest, request: Request, response: Response, auth: AuthDep) -> LoginView:
    """Check email and password and open a pending session. The second
    factor is always required next (``next_step``). Five failures per 15
    minutes per account or per IP lock further attempts (429)."""
    result = auth.login(
        body.email,
        body.password,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    set_session_cookies(response, result.session, secure=auth.settings.cookie_secure)
    return LoginView(
        user_id=result.user.id,
        display_name=result.user.display_name,
        next_step=result.next_step,
        csrf_token=result.session.csrf_token,
        passkey=result.passkey,
        deletion_due_at=result.deletion_due_at,
    )


@public_router.post(
    "/mfa/enrol",
    response_model=EnrolStartView,
    operation_id="startMfaEnrolment",
    dependencies=[*needs(Permission.SIGN_IN), SHOWN_ONCE],
)
def start_enrolment(session: SessionDep, auth: AuthDep) -> EnrolStartView:
    """A new authenticator secret (show it as a QR code of ``otpauth_uri``).
    Only while no second factor is set up."""
    start = auth.enrol_start(session)
    return EnrolStartView(secret=start.secret, otpauth_uri=start.otpauth_uri)


@public_router.post(
    "/mfa/enrol/confirm",
    response_model=MfaView,
    operation_id="confirmMfaEnrolment",
    dependencies=[*needs(Permission.SIGN_IN), SHOWN_ONCE],
)
def confirm_enrolment(
    body: MfaCodeRequest, request: Request, response: Response, session: SessionDep, auth: AuthDep
) -> MfaView:
    """Confirm the authenticator with a code. Completes the sign-in and
    returns ten recovery codes, shown once."""
    result = auth.enrol_confirm(
        session,
        body.code or "",
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.session is not None:
        set_session_cookies(response, result.session, secure=auth.settings.cookie_secure)
    return MfaView(
        method=result.method,
        csrf_token=result.session.csrf_token if result.session else None,
        recovery_codes=result.recovery_codes,
        recovery_codes_left=result.recovery_codes_left,
    )


@public_router.post(
    "/mfa/verify",
    response_model=MfaView,
    operation_id="verifyMfa",
    dependencies=[*needs(Permission.SIGN_IN), SHOWN_ONCE],
)
def verify_mfa(
    body: MfaCodeRequest, request: Request, response: Response, session: SessionDep, auth: AuthDep
) -> MfaView:
    """Send a TOTP ``code`` or a ``recovery_code``. On a pending session
    this completes the sign-in; on a signed-in session it refreshes the
    step-up window for sensitive actions."""
    result = auth.verify_mfa(
        session,
        code=body.code,
        recovery_code=body.recovery_code,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.session is not None:
        set_session_cookies(response, result.session, secure=auth.settings.cookie_secure)
    return MfaView(
        method=result.method,
        csrf_token=result.session.csrf_token if result.session else None,
        recovery_codes_left=result.recovery_codes_left,
    )


@public_router.post(
    "/passkeys/verify/options",
    response_model=PasskeyOptionsView,
    operation_id="startPasskeyVerification",
    dependencies=needs(Permission.SIGN_IN),
)
def start_passkey_verification(
    request: Request, session: SessionDep, auth: AuthDep
) -> PasskeyOptionsView:
    """Options to sign in (or step up) with a passkey or phone
    biometrics. Pass them to ``navigator.credentials.get`` and send the
    answer to ``POST /api/auth/passkeys/verify`` within five minutes."""
    return PasskeyOptionsView(options=auth.passkey_options(session, _relying_party(request, auth)))


@public_router.post(
    "/passkeys/verify",
    response_model=MfaView,
    operation_id="verifyPasskey",
    dependencies=[*needs(Permission.SIGN_IN), SHOWN_ONCE],
)
def verify_passkey(
    body: PasskeyAnswerRequest,
    request: Request,
    response: Response,
    session: SessionDep,
    auth: AuthDep,
) -> MfaView:
    """Check the passkey answer. On a pending session this completes the
    sign-in; on a signed-in session it refreshes the step-up window. A
    refused answer counts toward the second-factor limit."""
    result = auth.verify_passkey(
        session,
        _relying_party(request, auth),
        body.credential,
        ip=client_ip(request),
        user_agent=request.headers.get("user-agent"),
    )
    if result.session is not None:
        set_session_cookies(response, result.session, secure=auth.settings.cookie_secure)
    return MfaView(
        method=result.method,
        csrf_token=result.session.csrf_token if result.session else None,
        recovery_codes_left=result.recovery_codes_left,
    )


@public_router.post(
    "/logout", status_code=204, operation_id="logout", dependencies=needs(Permission.SIGN_IN)
)
def logout(request: Request, response: Response, auth: AuthDep) -> Response:
    """End the browser session (safe to call when already signed out).

    Reads are kept by the browser and asked again with their ``ETag``
    (:mod:`stonks.api.etag`), so signing out also tells it to drop them:
    nobody finds this person's portfolios in the cache of a shared device."""
    try:
        session = auth.session(
            session_token(request),
            csrf=request.headers.get("X-CSRF-Token"),
            unsafe=True,
        )
    except NotAuthenticated:
        session = None
    if session is not None:
        auth.logout(session.id_hash, actor=f"user:{session.user.id}", ip=client_ip(request))
    response.status_code = 204
    response.headers["Clear-Site-Data"] = '"cache"'
    clear_session_cookies(response, secure=auth.settings.cookie_secure)
    return response


# ---- open sign-up (no principal) ----------------------------------------------------


@public_router.get("/signup", response_model=SignupConfigView, operation_id="getSignupConfig")
def signup_config(request: Request, signup: SignupDep) -> SignupConfigView:
    """Whether sign-up is open, whether this server can send email, the
    captcha to show, the current legal versions, the password length and
    whether reads need a sign-in."""
    c = signup.config()
    return SignupConfigView(
        mode=c.mode,  # type: ignore[arg-type]
        email_available=c.email_available,
        captcha=CaptchaConfigView(provider=c.captcha_provider, site_key=c.captcha_site_key),  # type: ignore[arg-type]
        versions=LegalVersionsView(**c.versions),
        password=PasswordRulesView(min=c.password_min, max=c.password_max),
        reads_open=reads_open(request),
    )


def _watch_peer(request: Request) -> None:
    """Feed the proxy watch (a health warning when the peer looks like an
    untrusted proxy, security review M1)."""
    from stonks.signup.limits import PROXY_WATCH

    PROXY_WATCH.note(client_ip(request), get_api_config(request).trusted_proxies)


@public_router.post(
    "/signup",
    status_code=202,
    response_model=SignupAcceptedView,
    operation_id="signUp",
    dependencies=needs(Permission.PUBLIC),
)
def sign_up(body: SignupRequest, request: Request, signup: SignupDep) -> SignupAcceptedView:
    """Create an account. The answer is the same whether or not the email
    already has an account (that address gets an email instead). Field
    errors are 422 with ``errors[].code``: ``email_invalid``,
    ``email_domain_blocked``, ``name_invalid``, ``password_too_short``,
    ``password_too_long``, ``password_common``, ``consent_missing``. 403
    ``signup_closed`` or ``captcha_failed``; 429 ``rate_limited``."""
    _watch_peer(request)
    status = signup.sign_up(
        email=body.email,
        display_name=body.display_name,
        password=body.password,
        accept_terms=body.accept_terms,
        accept_risk=body.accept_risk,
        honeypot=body.website,
        captcha_token=body.captcha_token,
        timezone=body.timezone,
        ip=client_ip(request),
    )
    return SignupAcceptedView(status=status)


@public_router.post(
    "/signup/verify",
    response_model=VerifyView,
    operation_id="confirmEmail",
    dependencies=needs(Permission.PUBLIC),
)
def confirm_email(body: TokenRequest, request: Request, signup: SignupDep) -> VerifyView:
    """Spend the confirmation link's token (from the URL fragment). Never
    signs in. 400 ``link_used`` or ``link_invalid``."""
    return VerifyView(status=signup.confirm_email(body.token, ip=client_ip(request)))


@public_router.post(
    "/signup/resend",
    status_code=202,
    response_model=AcceptedView,
    operation_id="resendSignupLink",
    dependencies=needs(Permission.PUBLIC),
)
def resend_link(body: EmailRequest, request: Request, signup: SignupDep) -> AcceptedView:
    """Send a new confirmation link when that address has an unconfirmed
    account. Always 202 (429 ``rate_limited`` when asked too often)."""
    signup.resend(body.email, ip=client_ip(request))
    return AcceptedView()


@public_router.post(
    "/password/forgot",
    status_code=202,
    response_model=AcceptedView,
    operation_id="forgotPassword",
    dependencies=needs(Permission.PUBLIC),
)
def forgot_password(body: EmailRequest, request: Request, signup: SignupDep) -> AcceptedView:
    """Email a reset link when the address has an account. Always 202; 409
    ``email_unavailable`` when this server can't send email (that says
    nothing about the address)."""
    _watch_peer(request)
    signup.forgot_password(body.email, ip=client_ip(request))
    return AcceptedView()


@public_router.post(
    "/password/reset",
    status_code=204,
    operation_id="resetPasswordByLink",
    dependencies=needs(Permission.PUBLIC),
)
def reset_password_by_link(
    body: PasswordResetByLinkRequest, request: Request, signup: SignupDep
) -> Response:
    """Set a new password with a reset link's token. Signs out every
    session and revokes every API token. The second factor stays: an
    account that has one also sends ``code`` or ``recovery_code``, else
    401 ``second_factor_required`` (401 ``invalid_credentials`` for a
    wrong one). 400 ``link_used`` or ``link_invalid``; 422 password
    errors."""
    signup.reset_password(
        body.token,
        body.password,
        code=body.code,
        recovery_code=body.recovery_code,
        ip=client_ip(request),
    )
    return Response(status_code=204)


@public_router.post(
    "/invite/accept",
    status_code=204,
    operation_id="acceptInvite",
    dependencies=needs(Permission.PUBLIC),
)
def accept_invite(body: InviteAcceptRequest, request: Request, signup: SignupDep) -> Response:
    """Choose a first password with an invite link's token. It works once
    and opens no session: sign in next and set up the second factor. 400
    ``link_used`` or ``link_invalid``; 422 password errors, which keep the
    link."""
    signup.accept_invite(body.token, body.password, ip=client_ip(request))
    return Response(status_code=204)


@public_router.post(
    "/mfa/recovery",
    status_code=202,
    response_model=AcceptedView,
    operation_id="requestMfaRecovery",
    dependencies=needs(Permission.SIGN_IN),
)
def request_mfa_recovery(request: Request, session: SessionDep, signup: SignupDep) -> AcceptedView:
    """Lost the authenticator and the recovery codes: from the code screen
    (after the password), mail a link that confirms a reset of two-step
    sign-in. Self-registered accounts only (409 otherwise: ask an admin);
    409 ``email_unavailable`` when this server can't send email."""
    signup.request_mfa_recovery(session, ip=client_ip(request))
    return AcceptedView()


@public_router.post(
    "/password/reset/lost-factor",
    status_code=202,
    response_model=AcceptedView,
    operation_id="requestMfaRecoveryByResetLink",
    dependencies=needs(Permission.PUBLIC),
)
def request_mfa_recovery_by_link(
    body: TokenRequest, request: Request, signup: SignupDep
) -> AcceptedView:
    """Lost the password, the authenticator and the recovery codes: from
    the reset page, mail a link that confirms a reset of two-step sign-in.
    The reset link is checked, not spent. After the wait, a new reset link
    sets the password without a code. 400 ``link_used`` or
    ``link_invalid``; 409 for an account an admin made."""
    signup.request_mfa_recovery_by_link(body.token, ip=client_ip(request))
    return AcceptedView()


@public_router.post(
    "/mfa/recovery/confirm",
    response_model=MfaRecoveryView,
    operation_id="confirmMfaRecovery",
    dependencies=needs(Permission.PUBLIC),
)
def confirm_mfa_recovery(
    body: TokenRequest, request: Request, signup: SignupDep
) -> MfaRecoveryView:
    """Spend the link. The reset waits (72 hours by default) and takes
    effect at the first sign-in after ``due_at``; every channel of the
    account is told, and any signed-in session may cancel it. 400
    ``link_used`` or ``link_invalid``."""
    return MfaRecoveryView(due_at=signup.confirm_mfa_recovery(body.token, ip=client_ip(request)))


@public_router.post(
    "/alert-email/confirm",
    status_code=204,
    operation_id="confirmAlertEmail",
    dependencies=needs(Permission.PUBLIC),
)
def confirm_alert_email(body: TokenRequest, request: Request, services: ServicesDep) -> Response:
    """Spend the link mailed to a new alert address: alert emails go there
    from now on (REQ-NOTIF-MAIL-8). Never signs in. 400 ``link_used`` or
    ``link_invalid``."""
    services.notifications.confirm_alert_email(body.token, ip=client_ip(request))
    return Response(status_code=204)


@public_router.get(
    "/legal/{kind}", response_model=LegalDocumentView, operation_id="getLegalDocument"
)
def legal_document(kind: LegalKind, signup: SignupDep) -> LegalDocumentView:
    """The current text and version of the Terms, the Privacy notice or the
    risk notice."""
    return LegalDocumentView(
        kind=kind,
        version=signup.settings.versions[kind],
        text=legal_text(kind, contact_email=signup.settings.contact_email),
    )


@public_router.get("/contact", response_model=ContactView, operation_id="getContact")
def contact(signup: SignupDep) -> ContactView:
    """The contact address of this server, for questions about Stonks or
    personal data. Null when the admin has not set one."""
    return ContactView(email=signup.settings.contact_email)


# ---- the caller -------------------------------------------------------------------


@router.get("/check", response_model=AuthCheck, operation_id="checkAuth")
def check_auth() -> AuthCheck:
    """200 when the credential is valid, 401 otherwise (503 when a legacy
    token is sent but the server has none configured)."""
    return AuthCheck()


@router.get("/me", response_model=MeView, operation_id="getMe")
def me(principal: PrincipalDep, auth: AuthDep) -> MeView:
    """Who the credential belongs to, its scopes and second-factor state."""
    return _me_view(principal, auth)


@router.patch(
    "/me",
    response_model=MeView,
    operation_id="updateMe",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def update_me(
    body: MeUpdateRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> MeView:
    """Change your own display name (REQ-ACCT-ID-10). Audited."""
    auth.set_display_name(principal, body.display_name, ip=client_ip(request))
    return _me_view(principal, auth)


def _me_view(principal: Principal, auth: AuthService) -> MeView:
    info = auth.me(principal)
    return MeView(
        user_id=info.user.id,
        email=info.user.email,
        display_name=info.user.display_name,
        role=info.user.role,
        via=principal.via,
        scopes=sorted(principal.scopes, key=list(ApiScope).index),
        mfa_enrolled=info.mfa_enrolled,
        mfa_fresh=principal.mfa_fresh,
        passkeys=info.passkeys,
        toolsets=sorted(principal.toolsets) if principal.toolsets is not None else None,
        idle_sign_out_seconds=int(auth.settings.session_idle_hours * 3600)
        if principal.via == "session"
        else None,
        language=info.user.language,
        number_locale=info.user.number_locale,
        password_change_due=principal.password_due,
        timezone=info.user.timezone if info.user.timezone_set_at else None,
        access_request=access_request_view(info.access_request) if info.access_request else None,
    )


@router.put(
    "/me/language",
    response_model=LanguageView,
    operation_id="setMyLanguage",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def set_my_language(body: LanguageRequest, principal: PrincipalDep, auth: AuthDep) -> LanguageView:
    """Keep the console language on your account (REQ-QUAL-I18N-9), so
    every browser you sign in on opens in it. Null follows the browser."""
    return LanguageView(language=auth.set_language(principal, body.language).language)


@router.put(
    "/me/format",
    response_model=FormatView,
    operation_id="setMyFormat",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def set_my_format(body: FormatRequest, principal: PrincipalDep, auth: AuthDep) -> FormatView:
    """Keep the region format for figures and dates on your account
    (REQ-QUAL-I18N-4), so every browser you sign in on shows ``1.234,56 €``
    or ``€1,234.56`` the same way. Null follows the browser."""
    user = auth.set_number_locale(principal, body.number_locale)
    return FormatView(number_locale=user.number_locale)


@router.put(
    "/me/timezone",
    response_model=TimezoneView,
    operation_id="setMyTimezone",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def set_my_timezone(body: TimezoneRequest, principal: PrincipalDep, auth: AuthDep) -> TimezoneView:
    """Set your time zone (REQ-ACCT-ID-9). Every time you see, your quiet
    hours and your daily summary follow it. 422 ``timezone_unknown`` for a
    name that is not an IANA time zone."""
    user = auth.set_timezone(principal, body.timezone, only_if_unset=body.only_if_unset)
    return TimezoneView(timezone=user.timezone)


def _consent_views(auth: AuthService, user_id: str) -> list[ConsentView]:
    return [
        ConsentView(
            kind=r.kind,  # type: ignore[arg-type]
            version=r.version,
            accepted_version=r.accepted_version,
            accepted_at=r.accepted_at,
            due=r.due,
        )
        for r in auth.consent_status(user_id)
    ]


@router.get(
    "/consents",
    response_model=list[ConsentView],
    operation_id="listConsents",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def list_consents(principal: PrincipalDep, auth: AuthDep) -> list[ConsentView]:
    """The Terms, Privacy notice and risk notice: the current version, the
    one you accepted, and whether you still need to accept it."""
    return _consent_views(auth, principal.user_id)


@router.post(
    "/consents",
    response_model=list[ConsentView],
    operation_id="acceptConsents",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def accept_consents(
    body: ConsentAcceptRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> list[ConsentView]:
    """Accept the current version of the named documents. Allowed while
    consent is due (every other change answers 403 ``consent_required``)."""
    auth.accept_consents(principal, list(body.kinds), ip=client_ip(request))
    return _consent_views(auth, principal.user_id)


@router.post(
    "/password",
    status_code=204,
    operation_id="changePassword",
    dependencies=needs(Permission.PASSWORD_CHANGE),
)
def change_password(
    body: PasswordChangeRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> Response:
    """Change your password (fresh second factor needed). Your other
    sessions are signed out. API tokens and a linked Telegram chat go on:
    end them with ``POST /api/auth/access/end``. After a first password an
    admin set, 422 ``password_unchanged`` for the same one again."""
    auth.change_password(principal, body.current_password, body.new_password, ip=client_ip(request))
    return Response(status_code=204)


@router.get(
    "/mfa/recovery",
    response_model=MfaRecoveryView,
    operation_id="getMfaRecovery",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def get_mfa_recovery(principal: PrincipalDep, signup: SignupDep) -> MfaRecoveryView:
    """A waiting reset of your two-step sign-in, if someone asked for one."""
    return MfaRecoveryView(due_at=signup.mfa_recovery_due(principal))


@router.delete(
    "/mfa/recovery",
    status_code=204,
    operation_id="cancelMfaRecovery",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def cancel_mfa_recovery(request: Request, principal: PrincipalDep, signup: SignupDep) -> Response:
    """Cancel a waiting reset of your two-step sign-in. Only from a
    signed-in browser session."""
    signup.cancel_mfa_recovery(principal, ip=client_ip(request))
    return Response(status_code=204)


@router.post(
    "/recovery-codes",
    response_model=RecoveryCodesView,
    operation_id="regenerateRecoveryCodes",
    dependencies=[*needs(Permission.RECOVERY_CODES), SHOWN_ONCE],
)
def regenerate_recovery_codes(
    request: Request, principal: PrincipalDep, auth: AuthDep
) -> RecoveryCodesView:
    """Ten new recovery codes; the old ones stop working. Needs a fresh
    second factor."""
    return RecoveryCodesView(
        recovery_codes=auth.regenerate_recovery_codes(principal, ip=client_ip(request))
    )


# ---- passkeys ----------------------------------------------------------------------


@router.get(
    "/passkeys",
    response_model=Page[PasskeyView],
    operation_id="listPasskeys",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def list_passkeys(principal: PrincipalDep, auth: AuthDep, page: PageDep) -> Page[PasskeyView]:
    """Your passkeys: name, synced or not, when added and last used."""
    return page_of([_passkey_view(p) for p in auth.list_passkeys(principal)], page)


@router.post(
    "/passkeys/options",
    response_model=PasskeyOptionsView,
    operation_id="startPasskeyRegistration",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def start_passkey_registration(
    request: Request, principal: PrincipalDep, auth: AuthDep
) -> PasskeyOptionsView:
    """Options to add a passkey (pass them to
    ``navigator.credentials.create``). Needs a signed-in browser session
    with a fresh second factor and the authenticator app set up."""
    rp = _relying_party(request, auth)
    return PasskeyOptionsView(options=auth.passkey_registration_options(principal, rp))


@router.post(
    "/passkeys",
    status_code=201,
    response_model=PasskeyView,
    operation_id="addPasskey",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def add_passkey(
    body: PasskeyAddRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> PasskeyView:
    """Keep the passkey the browser just made. Only its public key is
    stored."""
    info = auth.add_passkey(
        principal,
        _relying_party(request, auth),
        body.credential,
        name=body.name,
        ip=client_ip(request),
    )
    return _passkey_view(info)


@router.delete(
    "/passkeys/{passkey_id}",
    status_code=204,
    operation_id="removePasskey",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def remove_passkey(
    passkey_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> Response:
    """Remove a passkey (a lost phone). Needs a fresh second factor;
    another person's passkey is a 404."""
    auth.remove_passkey(principal, passkey_id, ip=client_ip(request))
    return Response(status_code=204)


# ---- API tokens -------------------------------------------------------------------


@router.get("/tokens", response_model=Page[TokenView], operation_id="listApiTokens")
def list_tokens(principal: PrincipalDep, auth: AuthDep, page: PageDep) -> Page[TokenView]:
    """Your API tokens (never the secret), revoked ones included."""
    return page_of([_token_view(t) for t in auth.list_tokens(principal)], page)


@router.post(
    "/tokens",
    status_code=201,
    response_model=TokenCreatedView,
    operation_id="createApiToken",
    dependencies=[*needs(Permission.TOKENS_MANAGE), SHOWN_ONCE],
)
def create_token(
    body: TokenCreateRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> TokenCreatedView:
    """Create a token for scripts or the MCP server, from a signed-in
    session only. Scopes can't exceed your role; ``trade`` and ``admin``
    need a fresh second factor. The token is shown once."""
    info, token = auth.create_token(
        principal,
        name=body.name,
        scopes=body.scopes,
        expires_in_days=body.expires_in_days,
        ip=client_ip(request),
        toolsets=body.toolsets,
    )
    return TokenCreatedView(token=token, info=_token_view(info))


@router.get("/toolsets", response_model=Page[ToolsetView], operation_id="listMcpToolsets")
def list_toolsets(page: PageDep) -> Page[ToolsetView]:
    """The MCP tool groups a token can be limited to, in the order the MCP
    server registers them. A limited token keeps ``whoami`` too."""
    from stonks.mcp.toolsets import toolset_about

    views = [ToolsetView(name=n, about=a) for n, a in toolset_about()]
    return page_of(views, page)


@router.delete(
    "/tokens/{token_id}",
    status_code=204,
    operation_id="revokeApiToken",
    dependencies=needs(Permission.TOKENS_REVOKE),
)
def revoke_token(
    token_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> Response:
    """Revoke one of your tokens (another user's token is a 404)."""
    auth.revoke_token(principal, token_id, ip=client_ip(request))
    return Response(status_code=204)


@router.get(
    "/tokens/{token_id}/uses",
    response_model=Page[TokenUseView],
    operation_id="listApiTokenUses",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def list_token_uses(
    token_id: str, principal: PrincipalDep, auth: AuthDep, page: PageDep
) -> Page[TokenUseView]:
    """The last 20 uses of one of your tokens, newest first: time, address
    and part of the API. Calls from one address to one part within a minute
    count as one use. Another person's token is a 404."""
    uses = auth.token_uses(principal, token_id)
    return page_of([TokenUseView(**u.__dict__) for u in uses], page)


# ---- signed-in sessions (REQ-UX-SEC-3) ---------------------------------------------


class SessionView(BaseModel):
    #: A stable name for the session; it opens nothing.
    id: str
    created_at: UtcText
    last_seen_at: UtcText
    expires_at: UtcText
    ip: str | None
    #: ``Firefox on Windows``.
    device: str
    #: ``This computer``, ``Tailscale``, ``Home network`` or ``Internet``.
    place: str
    #: The session making this request.
    current: bool


class SessionsRevokedView(BaseModel):
    signed_out: int


class AccessEndRequest(BaseModel):
    #: Revoke every API token of yours.
    api_tokens: bool = False
    #: Unlink your Telegram chat.
    telegram: bool = False


class AccessEndedView(BaseModel):
    #: Working tokens that were revoked.
    api_tokens: int
    #: A Telegram chat was linked and is not any more.
    telegram: bool


def _session_view(s: SessionListing) -> SessionView:
    return SessionView(**s.__dict__)


@router.get(
    "/sessions",
    response_model=Page[SessionView],
    operation_id="listSessions",
    dependencies=needs(Permission.ACCOUNT_SELF),
)
def list_sessions(principal: PrincipalDep, auth: AuthDep, page: PageDep) -> Page[SessionView]:
    """Your signed-in sessions, the most recently used first."""
    return page_of([_session_view(s) for s in auth.list_sessions(principal)], page)


@router.post(
    "/sessions/sign-out-others",
    response_model=SessionsRevokedView,
    operation_id="signOutOtherSessions",
    dependencies=needs(Permission.ACCESS_END),
)
def sign_out_other_sessions(
    request: Request, principal: PrincipalDep, auth: AuthDep
) -> SessionsRevokedView:
    """Sign out every session but this one (fresh second factor needed)."""
    return SessionsRevokedView(
        signed_out=auth.revoke_other_sessions(principal, ip=client_ip(request))
    )


@router.delete(
    "/sessions/{session_id}",
    status_code=204,
    operation_id="signOutSession",
    dependencies=needs(Permission.ACCESS_END),
)
def sign_out_session(
    session_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> Response:
    """Sign out one of your sessions, with a fresh second factor (another
    person's is a 404)."""
    auth.revoke_session(principal, session_id, ip=client_ip(request))
    return Response(status_code=204)


@router.post(
    "/access/end",
    response_model=AccessEndedView,
    operation_id="endOtherAccess",
    dependencies=needs(Permission.ACCESS_END),
)
def end_other_access(
    body: AccessEndRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> AccessEndedView:
    """Revoke all your API tokens, unlink your Telegram chat, or both
    (fresh second factor needed). Both keep working after a password
    change, so the console offers this next. 422 when neither is chosen."""
    done = auth.end_other_access(
        principal, api_tokens=body.api_tokens, telegram=body.telegram, ip=client_ip(request)
    )
    return AccessEndedView(api_tokens=done.api_tokens, telegram=done.telegram)


# ---- user administration (admins) ---------------------------------------------------

_users_read = Depends(require_permission(Permission.USERS_READ))


@router.get(
    "/users", response_model=Page[UserView], operation_id="listUsers", dependencies=[_users_read]
)
def list_users(
    request: Request,
    principal: PrincipalDep,
    auth: AuthDep,
    signup: SignupDep,
    page: PageDep,
    origin: Annotated[
        Literal["admin", "self"] | None,
        Query(description="``self``: only accounts made by sign-up (New sign-ups)."),
    ] = None,
    approval: Annotated[
        Literal["pending", "approved"] | None,
        Query(description="``pending``: only accounts waiting for approval."),
    ] = None,
) -> Page[UserView]:
    """Every person with an account: identity, role, status. No holdings.
    With ``origin=self``: self-service accounts, pending approvals first,
    then newest. Every read is kept in the audit log."""
    if origin == "self":
        rows = signup.list_signups(
            principal, pending_only=approval == "pending", ip=client_ip(request)
        )
        views = [_user_view(r) for r in rows]
        if approval == "approved":
            views = [v for v in views if v.approval == "approved"]
        return page_of(views, page)
    users = [_user_view(u) for u in auth.list_users(principal, ip=client_ip(request))]
    if origin is not None:
        users = [u for u in users if u.origin == origin]
    if approval is not None:
        users = [u for u in users if u.approval == approval]
    return page_of(users, page)


@router.get(
    "/signups/pending",
    response_model=SignupsPendingView,
    operation_id="countPendingSignups",
    dependencies=[_users_read],
)
def count_pending_signups(principal: PrincipalDep, signup: SignupDep) -> SignupsPendingView:
    """How many accounts wait for approval (the People nav badge)."""
    return SignupsPendingView(count=signup.pending_count(principal))


@router.post(
    "/users/{user_id}/approve",
    response_model=UserView,
    operation_id="approveUser",
    dependencies=needs(Permission.USERS_MANAGE),
)
def approve_user(
    user_id: str, request: Request, principal: PrincipalDep, signup: SignupDep, auth: AuthDep
) -> UserView:
    """Approve an account that waits (fresh second factor needed). The
    person gets an email when this server can send one. 404 when it no
    longer exists, 409 when it isn't waiting."""
    signup.approve(principal, user_id, ip=client_ip(request))
    return _user_view(auth.sign_in_info_for(user_id))


@router.delete(
    "/users/{user_id}",
    response_model=UserDeletedView,
    operation_id="deleteUser",
    dependencies=needs(Permission.USERS_MANAGE),
)
def delete_user(
    user_id: str,
    request: Request,
    principal: PrincipalDep,
    signup: SignupDep,
    reason: Annotated[
        str,
        Query(
            min_length=1,
            max_length=500,
            description="Why the account is deleted, kept in the audit log.",
        ),
    ],
) -> UserDeletedView:
    """Delete an account with a reason (fresh second factor needed). One
    that never signed in and still waits is removed; any other has its
    personal data erased (409 for the last admin or a live portfolio)."""
    result = signup.delete_account(principal, user_id, reason=reason, ip=client_ip(request))
    return UserDeletedView(result=result)


@router.get(
    "/me/real-money",
    response_model=RealMoneyView,
    operation_id="getMyRealMoney",
)
def get_my_real_money(principal: PrincipalDep, services: ServicesDep) -> RealMoneyView:
    """Where you stand on the way to real money: every item still missing.
    You clear each one yourself (REQ-ACCT-REG-5, REQ-ACCT-REG-20)."""
    return services.real_money.mine(principal)


@router.get(
    "/users/{user_id}/real-money",
    response_model=RealMoneyView,
    operation_id="getUserRealMoney",
    dependencies=[_users_read],
)
def get_user_real_money(
    user_id: str, request: Request, principal: PrincipalDep, services: ServicesDep
) -> RealMoneyView:
    """What one person still misses before real money. Read only: they
    clear each item themselves."""
    return services.real_money.get(principal, user_id, ip=client_ip(request))


@router.get(
    "/users/{user_id}/quotas",
    response_model=QuotaOverridesView,
    operation_id="getUserQuotas",
    dependencies=[_users_read],
)
def get_user_quotas(
    user_id: str, request: Request, principal: PrincipalDep, services: ServicesDep
) -> QuotaOverridesView:
    """One person's quota overrides (defaults are in System settings)."""
    return QuotaOverridesView(
        overrides=services.quotas.overrides_for_admin(
            user_id, actor=principal.actor, ip=client_ip(request)
        )
    )


@router.patch(
    "/users/{user_id}/quotas",
    response_model=QuotaOverridesView,
    operation_id="setUserQuotas",
    dependencies=needs(Permission.USERS_MANAGE),
)
def set_user_quotas(
    user_id: str,
    body: QuotaOverridesView,
    request: Request,
    principal: PrincipalDep,
    services: ServicesDep,
) -> QuotaOverridesView:
    """Replace one person's quota overrides (fresh second factor needed)."""
    clean = services.quotas.set_overrides(
        user_id, body.overrides, actor=principal.actor, ip=client_ip(request)
    )
    return QuotaOverridesView(overrides=clean)


@router.post(
    "/users",
    status_code=201,
    response_model=UserView,
    operation_id="createUser",
    dependencies=needs(Permission.USERS_MANAGE),
)
def create_user(
    body: UserCreateRequest, request: Request, principal: PrincipalDep, auth: AuthDep
) -> UserView:
    """Add a person with a first password (fresh second factor needed). At
    the first sign-in they set up their own second factor and replace the
    password. ``POST /api/auth/users/invite`` needs no password."""
    info = auth.create_user(
        principal,
        email=body.email,
        display_name=body.display_name,
        role=body.role,
        password=body.password,
        ip=client_ip(request),
    )
    return _user_view(info)


def _invite_view(invite: Invite) -> InviteView:
    return InviteView(
        user=_user_view(invite.person),
        emailed=invite.emailed,
        link=invite.url,
        expires_at=invite.expires_at,
    )


@router.post(
    "/users/invite",
    status_code=201,
    response_model=InviteView,
    operation_id="inviteUser",
    dependencies=[*needs(Permission.USERS_MANAGE), SHOWN_ONCE],
)
def invite_user(
    body: InviteRequest, request: Request, principal: PrincipalDep, signup: SignupDep
) -> InviteView:
    """Add a person with a one-time link (fresh second factor needed). They
    choose their own password with it. The link is mailed when this server
    can send email, and is in the answer, once, when it can't."""
    return _invite_view(
        signup.invite(
            principal,
            email=body.email,
            display_name=body.display_name,
            role=body.role,
            ip=client_ip(request),
        )
    )


@router.post(
    "/users/{user_id}/invite",
    response_model=InviteView,
    operation_id="reinviteUser",
    dependencies=[*needs(Permission.USERS_MANAGE), SHOWN_ONCE],
)
def reinvite_user(
    user_id: str, request: Request, principal: PrincipalDep, signup: SignupDep
) -> InviteView:
    """A new invite link for a person who has not used theirs (fresh second
    factor needed). The older link stops working. 409 when no invite waits."""
    return _invite_view(signup.invite_again(principal, user_id, ip=client_ip(request)))


@router.patch(
    "/users/{user_id}",
    response_model=UserView,
    operation_id="updateUser",
    dependencies=needs(Permission.USERS_MANAGE),
)
def update_user(
    user_id: str,
    body: UserUpdateRequest,
    request: Request,
    principal: PrincipalDep,
    auth: AuthDep,
) -> UserView:
    """Change role or status. Disabling signs the person out everywhere and
    revokes their tokens. The last active admin stays an admin."""
    info = auth.update_user(
        principal, user_id, role=body.role, status=body.status, ip=client_ip(request)
    )
    return _user_view(info)


@router.put(
    "/users/{user_id}/email",
    response_model=UserView,
    operation_id="changeUserEmail",
    dependencies=needs(Permission.USERS_MANAGE),
)
def change_user_email(
    user_id: str,
    body: EmailChangeRequest,
    request: Request,
    principal: PrincipalDep,
    auth: AuthDep,
) -> UserView:
    """Change a person's sign-in email (fresh second factor needed). The
    change is audited and the person is told in their feed."""
    return _user_view(auth.change_email(principal, user_id, body.email, ip=client_ip(request)))


@router.post(
    "/users/{user_id}/password",
    status_code=204,
    operation_id="resetUserPassword",
    dependencies=needs(Permission.USERS_MANAGE),
)
def reset_user_password(
    user_id: str,
    body: PasswordResetRequest,
    request: Request,
    principal: PrincipalDep,
    auth: AuthDep,
) -> Response:
    """Set a new password for a person and sign them out."""
    auth.reset_password(principal, user_id, body.new_password, ip=client_ip(request))
    return Response(status_code=204)


@router.delete(
    "/users/{user_id}/mfa",
    status_code=204,
    operation_id="resetUserMfa",
    dependencies=needs(Permission.USERS_MANAGE),
)
def reset_user_mfa(
    user_id: str, request: Request, principal: PrincipalDep, auth: AuthDep
) -> Response:
    """Clear a person's second factor (lost phone). They set it up again at
    the next login."""
    auth.reset_mfa(principal, user_id, ip=client_ip(request))
    return Response(status_code=204)


#: The routers this module adds and their auth group (stonks.api.mounts).
MOUNTS = (
    Mount(router, "token"),
    Mount(public_router, "public"),
)
