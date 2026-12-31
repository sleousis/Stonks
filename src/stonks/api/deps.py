"""Shared dependencies: the services container, auth and pagination.

Every request resolves to one :class:`~stonks.auth.Principal` (session
cookie with CSRF, personal API token, or the legacy ``STONKS_API_TOKEN``
mapped to the bootstrap admin). See ``docs/security.md``."""

from __future__ import annotations

import hmac
import ipaddress
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import Depends, HTTPException, Query, Request, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from stonks.accounts import Role, Scope
from stonks.accounts.credential import bind_credential
from stonks.api.cookies import session_cookie
from stonks.api.request_id import adopt_client_request_id
from stonks.app.pagination import CURSOR_MAX_LENGTH
from stonks.app.services import Services
from stonks.auth import (
    ApiScope,
    AuthService,
    NotAuthenticated,
    Permission,
    PermissionDenied,
    Principal,
    SessionInfo,
    require,
)
from stonks.auth.errors import AuthError, PasswordChangeRequired, ReadsOpen
from stonks.auth.policy import NO_PRINCIPAL, POLICY, require_consent
from stonks.auth.token_uses import route_group
from stonks.config import ApiConfig

_bearer = HTTPBearer(
    auto_error=False,
    description="A personal API token (stk_...) or, while it lasts, STONKS_API_TOKEN",
)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: Set on ``request.state`` when the shared ``STONKS_API_TOKEN`` was used;
#: the answer then carries ``Deprecation: true`` and this warning.
LEGACY_CREDENTIAL_FLAG = "legacy_credential"
LEGACY_WARNING = (
    "STONKS_API_TOKEN is deprecated and stops working at the next release; "
    "use a personal API token (docs/security.md)"
)


def get_services(request: Request) -> Services:
    return request.app.state.services


def get_api_config(request: Request) -> ApiConfig:
    return request.app.state.services.context.settings.api


ServicesDep = Annotated[Services, Depends(get_services)]


def _is_loopback(host: str | None) -> bool:
    if not host:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


CSRF_HEADER = "X-CSRF-Token"


def get_auth(request: Request) -> AuthService:
    """The app's :class:`AuthService` (``Services.auth``). Tests may set
    ``app.state.auth`` to use another one."""
    override = getattr(request.app.state, "auth", None)
    return override if override is not None else get_services(request).auth


AuthDep = Annotated[AuthService, Depends(get_auth)]


def session_token(request: Request) -> str | None:
    """The browser session's cookie value, if the request carries one."""
    return session_cookie(request, secure=get_auth(request).settings.cookie_secure)


def get_signup(request: Request) -> Any:
    """The app's :class:`~stonks.signup.service.SignupService`. Tests may
    set ``app.state.signup`` to use another one."""
    override = getattr(request.app.state, "signup", None)
    return override if override is not None else get_services(request).signup


#: Unsafe routes a person may call while consent is due: accepting it, the
#: GDPR rights (export, deletion), a new password, and everything that only
#: stops trading (Owner S10). None of these may ever wait on a new text.
CONSENT_EXEMPT: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/auth/consents"),
        ("POST", "/api/auth/password"),
        ("POST", "/api/account/exports"),
        ("DELETE", "/api/account"),
        ("POST", "/api/auth/logout"),
        ("POST", "/api/halts/kill"),
        ("POST", "/api/halts/strategy-stops"),
        ("POST", "/api/orders/{client_id}/cancel"),
        ("POST", "/api/orders/drafts/{draft_id}/reject"),
        ("POST", "/api/portfolios/{portfolio_id}/live/stage/demote"),
        ("POST", "/api/stream/engine-books/{book_id}/stop"),
        ("POST", "/api/tickets/{ticket_id}/reject"),
        ("DELETE", "/api/connections/{connection_id}"),
    }
)

#: Routes that can open a position or only close one. The service reads
#: which, and asks for the consent (``auth.policy.require_consent``) unless
#: the request only closes or stops.
CONSENT_IN_SERVICE: frozenset[tuple[str, str]] = frozenset(
    {
        ("POST", "/api/orders/manual"),
        ("POST", "/api/orders/manual/preview"),
        ("POST", "/api/orders/{client_id}/change"),
        ("POST", "/api/orders/drafts/{draft_id}/approve"),
        ("POST", "/api/tickets/approve"),
        ("PATCH", "/api/subscriptions/{subscription_id}"),
    }
)


#: All a person may call before they replace the first password an admin set
#: (REQ-ACCT-AUTH-12): who they are, the change itself, and the two display
#: settings the console keeps in step at sign-in. Sign-out needs no principal.
PASSWORD_DUE_ALLOWED: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/api/auth/me"),
        ("GET", "/api/auth/check"),
        ("POST", "/api/auth/password"),
        ("PUT", "/api/auth/me/language"),
        ("PUT", "/api/auth/me/timezone"),
    }
)

#: Everything a deputy may call (REQ-OPS-ABS-2): read the status, stop
#: trading, and keep their own sign-in. Any other route answers 403, a new
#: one too: adding a route here is a decision, and a test walks every route.
DEPUTY_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        # Status.
        ("GET", "/api/health"),
        ("GET", "/api/health/live"),
        ("GET", "/api/health/ready"),
        ("GET", "/api/health/report"),
        ("GET", "/api/status/outages"),
        ("GET", "/api/status/page"),
        ("GET", "/api/halts"),
        ("GET", "/api/halts/{halt_id}"),
        # Stop trading. It also cancels the orders working at the broker, and
        # pressing it again sends the cancels again.
        ("POST", "/api/halts/kill"),
        # The yearly practice: stops one paper portfolio an admin arranged.
        ("GET", "/api/deputy-practice"),
        ("POST", "/api/deputy-practice/start"),
        ("POST", "/api/deputy-practice/stop"),
        ("POST", "/api/deputy-practice/finish"),
        # Their own account and second factor.
        ("GET", "/api/auth/check"),
        ("GET", "/api/auth/me"),
        ("PATCH", "/api/auth/me"),
        ("PUT", "/api/auth/me/language"),
        ("GET", "/api/auth/signup"),
        ("GET", "/api/auth/legal/{kind}"),
        ("GET", "/api/auth/consents"),
        ("POST", "/api/auth/consents"),
        ("POST", "/api/auth/password"),
        ("POST", "/api/auth/recovery-codes"),
        ("GET", "/api/auth/mfa/recovery"),
        ("DELETE", "/api/auth/mfa/recovery"),
        ("GET", "/api/auth/passkeys"),
        ("POST", "/api/auth/passkeys"),
        ("POST", "/api/auth/passkeys/options"),
        ("DELETE", "/api/auth/passkeys/{passkey_id}"),
        ("GET", "/api/auth/sessions"),
        ("POST", "/api/auth/sessions/sign-out-others"),
        ("DELETE", "/api/auth/sessions/{session_id}"),
        # The rights every person has over their own data.
        ("GET", "/api/account/exports"),
        ("POST", "/api/account/exports"),
        ("GET", "/api/account/exports/{export_id}/download"),
        ("GET", "/api/account/deletion"),
        ("DELETE", "/api/account"),
    }
)


def _check_first_password(request: Request, principal: Principal) -> None:
    """403 ``password_change_required`` on every other route, reads
    included, while the first password still stands."""
    if not principal.password_due:
        return
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    if (request.method, path) not in PASSWORD_DUE_ALLOWED:
        raise PasswordChangeRequired()


def _check_deputy(request: Request, principal: Principal) -> None:
    """403 for a deputy on any route outside :data:`DEPUTY_ROUTES`. Every
    way to a principal passes here, so no router can forget it."""
    if principal.role is not Role.DEPUTY:
        return
    path = getattr(request.scope.get("route"), "path", None)
    if (request.method, path) not in DEPUTY_ROUTES:
        raise PermissionDenied("a deputy can read the status and stop trading, nothing else")


def _check_consent(request: Request, principal: Principal) -> None:
    """403 ``consent_required`` on an unsafe request while the person has
    not accepted the current terms, privacy notice or risk notice."""
    if not principal.consent_due or request.method in _SAFE_METHODS:
        return
    route = request.scope.get("route")
    path = getattr(route, "path", request.url.path)
    if (request.method, path) in CONSENT_EXEMPT | CONSENT_IN_SERVICE:
        return
    require_consent(principal)


def client_ip(request: Request) -> str | None:
    """The peer address (already the real client behind a trusted proxy:
    ``stonks serve`` applies ``X-Forwarded-For`` from those only)."""
    return request.client.host if request.client else None


def _resolve(request: Request, creds: HTTPAuthorizationCredentials | None) -> Principal:
    """One principal per request, cached on ``request.state``.

    A bearer token wins (an API token ``stk_...`` or the legacy
    ``STONKS_API_TOKEN``); otherwise the session cookie, which also needs
    the ``X-CSRF-Token`` header on unsafe methods. A session still waiting
    for its second factor is refused (401 ``mfa_required``)."""
    cached = getattr(request.state, "principal", None)
    if cached is not None:
        bind_credential(cached.via, cached.credential_id)
        return cached
    auth = get_auth(request)
    if creds is not None:
        principal = auth.principal_for_bearer(
            creds.credentials, ip=client_ip(request), route_group=_route_group(request)
        )
    elif cookie := session_token(request):
        principal = auth.principal_for_session(
            cookie,
            csrf=request.headers.get(CSRF_HEADER),
            unsafe=request.method not in _SAFE_METHODS,
        )
    elif request.method in _SAFE_METHODS and _reads_open(request):
        raise ReadsOpen()
    else:
        raise NotAuthenticated()
    _check_deputy(request, principal)
    _check_first_password(request, principal)
    request.state.principal = principal
    adopt_client_request_id(request)
    bind_credential(principal.via, principal.credential_id)
    if principal.via == "legacy":
        setattr(request.state, LEGACY_CREDENTIAL_FLAG, True)
    _count(request, principal)
    return principal


def _route_group(request: Request) -> str:
    """The part of the API the matched route belongs to (``portfolio``)."""
    route = request.scope.get("route")
    return route_group(getattr(route, "path", request.url.path))


def _count(request: Request, principal: Principal) -> None:
    """One request against the credential's safety ceiling (429 over it).
    Keyed per credential: one session, one token, the legacy token."""
    ceiling = getattr(request.app.state, "rate_ceiling", None)
    if ceiling is None:
        return
    key = f"{principal.via}:{principal.credential_id or principal.user_id}"
    ceiling.hit(key, get_api_config(request).rate_ceiling_per_minute)


def _reads_open(request: Request) -> bool:
    """True when :func:`authorize` lets this request's reads through
    without a credential."""
    cfg = get_api_config(request)
    return cfg.open_reads_on_loopback and _is_loopback(client_ip(request))


def authorize(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Applied to every ``/api`` router except health.

    Keyed on the HTTP method so a new mutating route can't forget auth:
    anything other than GET/HEAD/OPTIONS always needs a principal whose
    credential may write (scope ``trade``, ``lab`` or ``admin``); reads skip
    auth only when ``open_reads_on_loopback`` is on and the peer is a
    loopback address.
    """
    safe = request.method in _SAFE_METHODS
    if safe and _reads_open(request):
        return
    principal = _resolve(request, creds)
    if principal.confined and not _route_grants(request, principal):
        raise PermissionDenied("this credential only reaches its own routes")
    if not safe and not principal.can_write and not _route_allows_readers(request):
        raise PermissionDenied("this credential is read-only")
    _check_consent(request, principal)


def _route_grants(request: Request, principal: Principal) -> bool:
    """True when the matched route declares a permission one of
    ``principal``'s scopes grants (a lab worker token on a worker route)."""
    permission = declared_permission(request.scope.get("route"))
    return permission is not None and bool(POLICY[permission].scopes & principal.scopes)


def _route_allows_readers(request: Request) -> bool:
    """True when the matched route declares a permission a read-only
    credential may hold (``data.read``: stream tokens, marking your feed
    read). That route's own check then decides."""
    permission = declared_permission(request.scope.get("route"))
    return permission is not None and ApiScope.READ in POLICY[permission].scopes


def require_token(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    """Always demands a principal, whatever the method or peer: for routes
    about the caller (``/api/auth/*``). A machine credential (a lab worker
    token) reaches only the routes its scope grants, as in :func:`authorize`."""
    principal = _resolve(request, creds)
    if principal.confined and not _route_grants(request, principal):
        raise PermissionDenied("this credential only reaches its own routes")
    _check_consent(request, principal)


def authorize_stream(
    request: Request,
    job_id: str,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    token: Annotated[
        str | None,
        Query(
            max_length=512,
            description="Stream token from POST /api/jobs/{job_id}/stream-token, for "
            "clients (browser EventSource) that cannot send the bearer header.",
        ),
    ] = None,
) -> None:
    """Auth for a job's event stream: a valid stream token for *this* job
    whose user is still active, or whatever :func:`authorize` accepts. A bad
    token is always 401."""
    if token is not None:
        user_id = get_services(request).jobs.verify_stream_token(job_id, token)
        if user_id is not None and get_auth(request).is_active_user(user_id):
            return
        raise HTTPException(status_code=401, detail="invalid or expired stream token")
    authorize(request, creds)


def current_principal(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """The authenticated principal. Always demands a credential: loopback
    reads carry no principal, so personal data has no open-reads exemption."""
    return _resolve(request, creds)


PrincipalDep = Annotated[Principal, Depends(current_principal)]


def optional_principal(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal | None:
    """The caller, or ``None`` for a credential-less loopback read that
    :func:`authorize` let through (``open_reads_on_loopback``, dev only).
    Routes over "global, attributed" rows (jobs, drafts) scope by it."""
    if creds is None and not session_token(request):
        return getattr(request.state, "principal", None)
    return _resolve(request, creds)


OptionalPrincipalDep = Annotated[Principal | None, Depends(optional_principal)]


def signed_in_principal(request: Request) -> Principal | None:
    """The caller when a credential checks out, else ``None``; never
    refuses. For open routes that show a signed-in caller a little more
    (the version on ``/api/health``, REQ-OPS-HLT-6). Reads the header
    itself, so the route stays open in the OpenAPI spec."""
    scheme, _, token = (request.headers.get("authorization") or "").partition(" ")
    creds = (
        HTTPAuthorizationCredentials(scheme=scheme, credentials=token.strip())
        if scheme.lower() == "bearer" and token.strip()
        else None
    )
    if creds is None and not session_token(request):
        return None
    try:
        return _resolve(request, creds)
    except AuthError:
        return None


SignedInDep = Annotated[Principal | None, Depends(signed_in_principal)]


def current_scope(principal: PrincipalDep) -> Scope:
    """The principal's data scope, for user-scoped routes (connections,
    push, notifications, audited runs)."""
    return principal.scope


ScopeDep = Annotated[Scope, Depends(current_scope)]


def owned_portfolio_id(
    services: ServicesDep,
    principal: PrincipalDep,
    portfolio_id: Annotated[
        str | None,
        Query(
            max_length=64,
            description="One of your portfolios (404 otherwise). Default: your own book.",
        ),
    ] = None,
) -> str:
    """The portfolio a read is about, checked against the caller: another
    user's id is a 404 (admins included; they get totals instead)."""
    return services.portfolio.resolve(principal, portfolio_id)


PortfolioIdDep = Annotated[str, Depends(owned_portfolio_id)]


_PERMISSION_ATTR = "__stonks_permission__"


def require_permission(permission: Permission) -> Callable[..., None]:
    """Route dependency: ``Depends(require_permission(Permission.X))``.

    Every unsafe route declares one (a test walks the route table). The
    OpenAPI spec lists it per operation as ``x-permission``. ``public`` and
    ``auth.sign_in`` only declare: nobody is signed in on those routes."""

    def check(principal: PrincipalDep) -> None:
        require(principal, permission)

    def declare_only() -> None:
        """Nobody is signed in yet, so there is nothing to check."""

    dependency: Callable[..., None] = declare_only if permission in NO_PRINCIPAL else check
    dependency.__name__ = f"require_{permission.name.lower()}"
    setattr(dependency, _PERMISSION_ATTR, permission)
    return dependency


def needs(permission: Permission) -> list[Any]:
    """``dependencies=needs(Permission.X)`` on a route decorator."""
    return [Depends(require_permission(permission))]


def _shown_once(response: Response) -> None:
    """The answer holds a one-time secret: no browser and no kept
    ``Idempotency-Key`` answer may store it (:mod:`stonks.api.idempotency`)."""
    response.headers["Cache-Control"] = "no-store"


#: Added to the dependencies of a route whose answer shows a secret once (a
#: token, recovery codes, a private link). A test finds a route without it.
SHOWN_ONCE = Depends(_shown_once)


def busy_slot(kind: Literal["import", "export"]) -> Any:
    """``Depends(busy_slot("import"))``: the request holds one of the
    person's slots of that kind while it runs (REQ-BOOKS-LIM-2), and a
    request over ``[api] imports_at_once_per_person`` or
    ``exports_at_once_per_person`` answers 429 with ``Retry-After``."""

    def dependency(request: Request, principal: PrincipalDep) -> Iterator[None]:
        slots = getattr(request.app.state, "person_slots", None)
        if slots is None:
            yield
            return
        cfg = get_api_config(request)
        limit = (
            cfg.imports_at_once_per_person if kind == "import" else cfg.exports_at_once_per_person
        )
        release = slots.take(
            kind, principal.user_id, limit, retry_after=cfg.busy_retry_after_seconds
        )
        try:
            yield
        finally:
            release()

    dependency.__name__ = f"busy_{kind}_slot"
    return Depends(dependency)


def permission_of(call: object) -> Permission | None:
    """The permission a :func:`require_permission` dependency checks."""
    return getattr(call, _PERMISSION_ATTR, None)


def declared_permission(route: Any) -> Permission | None:
    """The permission a matched route declares, or ``None``."""
    dependant = getattr(route, "dependant", None)
    return None if dependant is None else _declared_permission(dependant)


def _declared_permission(dependant: Any) -> Permission | None:
    """The permission a route's dependency tree declares with :func:`needs`."""
    for dep in dependant.dependencies:
        perm = permission_of(dep.call) or _declared_permission(dep)
        if perm is not None:
            return perm
    return None


def route_permissions(routes: Iterable[Any]) -> list[tuple[str, str, Permission]]:
    """``(method, path, permission)`` for every route that declares one,
    through included routers."""
    from fastapi.routing import APIRoute

    out: list[tuple[str, str, Permission]] = []
    for route in routes:
        if isinstance(route, APIRoute):
            perm = _declared_permission(route.dependant)
            if perm is not None:
                out.extend((m, route.path, perm) for m in sorted(route.methods or ()))
        elif hasattr(route, "original_router"):
            out.extend(route_permissions(route.original_router.routes))
    return out


def current_session(request: Request) -> SessionInfo:
    """The browser session behind the cookie, pending or full (for the
    second-factor routes). Unsafe methods need the CSRF header."""
    return get_auth(request).session(
        session_token(request),
        csrf=request.headers.get(CSRF_HEADER),
        unsafe=request.method not in _SAFE_METHODS,
    )


SessionDep = Annotated[SessionInfo, Depends(current_session)]


class MetricsAccessConfig(BaseSettings):
    """Who may scrape ``GET /metrics`` (env-only, like the API token):

    - ``STONKS_METRICS_TOKEN``: a scrape-only bearer token. The API token is
      deliberately not accepted, so Prometheus never holds an admin credential.
    - ``STONKS_METRICS_ALLOW_LOOPBACK`` (default true): scrapes from a
      loopback peer need no token.
    """

    model_config = SettingsConfigDict(env_prefix="STONKS_METRICS_", extra="ignore")

    token: SecretStr | None = None
    allow_loopback: bool = True


def authorize_metrics(
    request: Request,
    creds: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> None:
    cfg: MetricsAccessConfig = request.app.state.metrics_access
    if creds is None:
        client = request.client.host if request.client else None
        if cfg.allow_loopback and _is_loopback(client):
            return
    elif cfg.token is not None and hmac.compare_digest(
        creds.credentials.encode("utf-8"), cfg.token.get_secret_value().encode("utf-8")
    ):
        return
    raise HTTPException(
        status_code=401,
        detail="metrics need the scrape token (STONKS_METRICS_TOKEN) or a loopback peer",
        headers={"WWW-Authenticate": "Bearer"},
    )


@dataclass(frozen=True)
class PageParams:
    limit: int
    offset: int


def page_params(
    request: Request,
    limit: Annotated[int | None, Query(ge=1, description="page size")] = None,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> PageParams:
    """The page a list route reads. A ``limit`` above ``max_page_size`` is
    clamped to it, not refused (REQ-BOOKS-LIM-3): the answer's ``limit``
    says the size served."""
    cfg = get_api_config(request)
    size = cfg.default_page_size if limit is None else limit
    return PageParams(limit=min(size, cfg.max_page_size), offset=offset)


PageDep = Annotated[PageParams, Depends(page_params)]


@dataclass(frozen=True)
class CursorPageParams(PageParams):
    """A page of a fast-growing list: ``limit`` and ``offset``, or a
    ``cursor`` from the last page's ``next_cursor`` (REQ-API-LIST-3)."""

    cursor: str | None = None


def cursor_page_params(
    page: PageDep,
    cursor: Annotated[
        str | None,
        Query(
            max_length=CURSOR_MAX_LENGTH,
            description="the next_cursor of the page before; stable while new rows arrive",
        ),
    ] = None,
) -> CursorPageParams:
    if cursor is not None and page.offset:
        from stonks.app.errors import ValidationError

        raise ValidationError("pass either cursor or offset, not both")
    return CursorPageParams(limit=page.limit, offset=page.offset, cursor=cursor)


CursorPageDep = Annotated[CursorPageParams, Depends(cursor_page_params)]
