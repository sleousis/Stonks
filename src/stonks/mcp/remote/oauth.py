"""OAuth for the remote MCP (REQ-API-MCP-22).

The remote MCP is its own small authorization server (MCP authorization,
OAuth 2.1 with PKCE and dynamic client registration; the SDK serves the
``/authorize``, ``/token``, ``/register`` and ``/revoke`` endpoints). To
sign in, a person pastes one of their personal API tokens (``stk_...``,
made in the web app under Settings > API tokens) on the sign-in page. The
token is checked against ``GET /api/auth/me`` and stays in memory only;
the client gets short-lived OAuth tokens that map to it. So a remote tool
can do exactly what that personal token may do, with its toolsets and
scopes, and a revoked API token stops working at once. The shared
``STONKS_API_TOKEN`` is refused (it acts as the bootstrap admin).

Everything lives in memory: after a restart, clients sign in again.
"""

from __future__ import annotations

import html
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs

from mcp.server.auth.provider import (
    AccessToken,
    AuthorizationCode,
    AuthorizationParams,
    RefreshToken,
    TokenError,
    construct_redirect_uri,
)
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse, Response

from stonks.mcp.remote.settings import McpRemoteSettings

LOGIN_PATH = "/oauth/login"
_PERSONAL_PREFIX = "stk_"
_MAX_FORM_BYTES = 8 * 1024

#: ``api_token -> GET /api/auth/me`` as a dict, or None when refused.
WhoAmI = Callable[[str], Awaitable[dict[str, Any] | None]]


@dataclass(frozen=True)
class Grant:
    """Who a sign-in is for: their personal token and what it may use."""

    api_token: str
    user_id: str
    toolsets: frozenset[str] | None


@dataclass(frozen=True)
class _Pending:
    client_id: str
    params: AuthorizationParams
    created: float


def _new_secret() -> str:
    return secrets.token_urlsafe(32)


class StonksOAuthProvider:
    """In-memory OAuth provider (the SDK's ``OAuthAuthorizationServerProvider``)."""

    def __init__(
        self,
        settings: McpRemoteSettings,
        whoami: WhoAmI,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.settings = settings
        self._whoami = whoami
        self._now = clock
        self._clients: dict[str, OAuthClientInformationFull] = {}
        self._pending: OrderedDict[str, _Pending] = OrderedDict()
        self._codes: dict[str, tuple[AuthorizationCode, Grant]] = {}
        self._access: dict[str, tuple[AccessToken, Grant]] = {}
        self._refresh: dict[str, tuple[RefreshToken, Grant]] = {}

    # --- what the remote server asks ---------------------------------------------

    def grant_for(self, access_token: str) -> Grant | None:
        found = self._access.get(access_token)
        if found is None:
            return None
        token, grant = found
        if token.expires_at is not None and token.expires_at < self._now():
            self._access.pop(access_token, None)
            return None
        return grant

    # --- clients ------------------------------------------------------------------

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return self._clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        if client_info.client_id is None:
            raise ValueError("client_id is required")
        self._clients[client_info.client_id] = client_info

    # --- authorization ------------------------------------------------------------

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        assert client.client_id is not None
        self._prune()
        while len(self._pending) >= self.settings.max_pending_logins:
            self._pending.popitem(last=False)
        request_id = _new_secret()
        self._pending[request_id] = _Pending(client.client_id, params, self._now())
        return f"{self.settings.base_url}{LOGIN_PATH}?request={request_id}"

    async def login_page(self, request: Request) -> Response:
        """GET: the sign-in form. POST: check the token, then redirect back
        to the client with an authorization code."""
        if request.method == "GET":
            request_id = request.query_params.get("request", "")
            if self._live_pending(request_id) is None:
                return _page(None, "This sign-in link has expired. Start again from your app.", 400)
            return _page(request_id, None)
        body = await request.body()
        if len(body) > _MAX_FORM_BYTES:
            return _page(None, "The form is too large.", 413)
        form = parse_qs(body.decode(errors="ignore"))
        request_id = (form.get("request") or [""])[0]
        api_token = (form.get("token") or [""])[0].strip()
        pending = self._live_pending(request_id)
        if pending is None:
            return _page(None, "This sign-in link has expired. Start again from your app.", 400)
        if not api_token.startswith(_PERSONAL_PREFIX):
            return _page(
                request_id,
                "Paste a personal API token (it starts with stk_). Make one in the web app "
                "under Settings > API tokens.",
                400,
            )
        me = await self._whoami(api_token)
        if me is None or not me.get("user_id"):
            return _page(request_id, "That token was refused. Check it or make a new one.", 401)
        self._pending.pop(request_id, None)
        groups = me.get("toolsets")
        grant = Grant(
            api_token=api_token,
            user_id=str(me["user_id"]),
            toolsets=None if groups is None else frozenset(str(g) for g in groups),
        )
        code = AuthorizationCode(
            code=_new_secret(),
            scopes=pending.params.scopes or [],
            expires_at=self._now() + self.settings.auth_code_ttl_seconds,
            client_id=pending.client_id,
            code_challenge=pending.params.code_challenge,
            redirect_uri=pending.params.redirect_uri,
            redirect_uri_provided_explicitly=pending.params.redirect_uri_provided_explicitly,
            resource=pending.params.resource,
            subject=grant.user_id,
        )
        self._codes[code.code] = (code, grant)
        target = construct_redirect_uri(
            str(pending.params.redirect_uri), code=code.code, state=pending.params.state
        )
        return RedirectResponse(target, status_code=302)

    async def load_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: str
    ) -> AuthorizationCode | None:
        found = self._codes.get(authorization_code)
        if found is None:
            return None
        code, _ = found
        if code.client_id != client.client_id or code.expires_at < self._now():
            return None
        return code

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode
    ) -> OAuthToken:
        _, grant = self._codes.pop(authorization_code.code)
        return self._issue(client, grant, authorization_code.scopes, authorization_code.resource)

    # --- tokens -------------------------------------------------------------------

    async def load_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: str
    ) -> RefreshToken | None:
        found = self._refresh.get(refresh_token)
        if found is None:
            return None
        token, _ = found
        expired = token.expires_at is not None and token.expires_at < self._now()
        if token.client_id != client.client_id or expired:
            return None
        return token

    async def exchange_refresh_token(
        self,
        client: OAuthClientInformationFull,
        refresh_token: RefreshToken,
        scopes: list[str],
    ) -> OAuthToken:
        _, grant = self._refresh.pop(refresh_token.token)
        # A revoked or expired API token ends the remote sign-in too.
        if await self._whoami(grant.api_token) is None:
            raise TokenError("invalid_grant", "the API token behind this sign-in was revoked")
        return self._issue(client, grant, scopes or refresh_token.scopes, refresh_token.resource)

    async def load_access_token(self, token: str) -> AccessToken | None:
        found = self._access.get(token)
        if found is None:
            return None
        access, _ = found
        if access.expires_at is not None and access.expires_at < self._now():
            self._access.pop(token, None)
            return None
        return access

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        grant = (self._access.get(token.token) or self._refresh.get(token.token) or (None, None))[1]
        if grant is None:
            return
        # Revoking either token ends the whole sign-in.
        for store in (self._access, self._refresh):
            for key in [k for k, (_, g) in store.items() if g is grant]:
                store.pop(key, None)

    async def exchange_identity_assertion(self, client: Any, params: Any) -> OAuthToken:
        raise TokenError("unsupported_grant_type", "identity assertions are not accepted")

    # --- helpers ------------------------------------------------------------------

    def _issue(
        self,
        client: OAuthClientInformationFull,
        grant: Grant,
        scopes: list[str],
        resource: str | None,
    ) -> OAuthToken:
        assert client.client_id is not None
        now = int(self._now())
        access = AccessToken(
            token=_new_secret(),
            client_id=client.client_id,
            scopes=scopes,
            expires_at=now + self.settings.access_token_ttl_seconds,
            resource=resource,
            subject=grant.user_id,
        )
        refresh = RefreshToken(
            token=_new_secret(),
            client_id=client.client_id,
            scopes=scopes,
            expires_at=now + self.settings.refresh_token_ttl_seconds,
            resource=resource,
            subject=grant.user_id,
        )
        self._access[access.token] = (access, grant)
        self._refresh[refresh.token] = (refresh, grant)
        return OAuthToken(
            access_token=access.token,
            expires_in=self.settings.access_token_ttl_seconds,
            scope=" ".join(scopes) or None,
            refresh_token=refresh.token,
        )

    def _live_pending(self, request_id: str) -> _Pending | None:
        pending = self._pending.get(request_id) if request_id else None
        if pending is None:
            return None
        if pending.created + self.settings.auth_code_ttl_seconds < self._now():
            self._pending.pop(request_id, None)
            return None
        return pending

    def _prune(self) -> None:
        now = self._now()
        ttl = self.settings.auth_code_ttl_seconds
        for key in [k for k, p in self._pending.items() if p.created + ttl < now]:
            self._pending.pop(key, None)
        for key in [k for k, (c, _) in self._codes.items() if c.expires_at < now]:
            self._codes.pop(key, None)
        for store in (self._access, self._refresh):
            for key in [
                k for k, (t, _) in store.items() if t.expires_at is not None and t.expires_at < now
            ]:
                store.pop(key, None)


_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="referrer" content="no-referrer">
<title>Sign in to Stonks MCP</title>
<style>
body{{font:16px/1.5 system-ui,sans-serif;margin:0;padding:24px;max-width:28rem}}
h1{{font-size:1.25rem}}label{{display:block;font-weight:600;margin-top:16px}}
input{{width:100%;box-sizing:border-box;font:inherit;padding:12px;min-height:44px}}
button{{margin-top:16px;width:100%;min-height:44px;font:inherit;font-weight:600}}
.error{{color:#b00020}}
</style></head><body>
<h1>Sign in to the Stonks MCP</h1>
<p>Paste one of your personal API tokens. The tools then act as you, with that
token's limits. Make a token in the web app under Settings &gt; API tokens.</p>
{error}
{form}
</body></html>"""

_FORM = """<form method="post" action="{action}" autocomplete="off">
<input type="hidden" name="request" value="{request}">
<label for="token">Personal API token</label>
<input id="token" name="token" type="password" required autocapitalize="off" spellcheck="false">
<button type="submit">Sign in</button>
</form>"""


def _page(request_id: str | None, error: str | None, status: int = 200) -> HTMLResponse:
    form = (
        _FORM.format(action=LOGIN_PATH, request=html.escape(request_id, quote=True))
        if request_id
        else ""
    )
    err = f'<p class="error" role="alert">{html.escape(error)}</p>' if error else ""
    return HTMLResponse(
        _PAGE.format(error=err, form=form),
        status_code=status,
        headers={
            "Cache-Control": "no-store",
            "X-Frame-Options": "DENY",
            # No form-action: the sign-in redirects to the client's own callback.
            "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; "
            "frame-ancestors 'none'",
        },
    )
