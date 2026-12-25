"""The remote MCP: the same tools over Streamable HTTP with OAuth
(REQ-API-MCP-22). ``stonks mcp --remote`` runs it; ``stonks mcp`` stays
stdio on the home PC.

Layers, outside in: :class:`~stonks.mcp.remote.network.PeerGuard` (403 off
the tailnet), the SDK's Host/Origin check, OAuth bearer auth, then
:class:`ToolsetGate` (a token limited to some tool groups sees and calls
only those), then the tools over :class:`RemoteApiClient` as the signed-in
user. The server is stateless per request, so each call runs as the user
of its own access token.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from urllib.parse import urlsplit

import httpx2
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.settings import AuthSettings, ClientRegistrationOptions, RevocationOptions
from mcp.server.transport_security import TransportSecuritySettings
from mcp.shared.exceptions import MCPError
from mcp.types import INVALID_PARAMS, CallToolResult, TextContent

from stonks.mcp.call_log import log_tool_call
from stonks.mcp.prompts import PROMPTS
from stonks.mcp.remote.api import RemoteApiClient
from stonks.mcp.remote.network import PeerGuard
from stonks.mcp.remote.oauth import LOGIN_PATH, Grant, StonksOAuthProvider, WhoAmI
from stonks.mcp.remote.settings import McpRemoteSettings
from stonks.mcp.resources import GATE_TOOL
from stonks.mcp.server import build_server_with_groups
from stonks.mcp.toolsets import allowed

MCP_PATH = "/mcp"

#: The lists a token's tool groups limit, and the field each one's rows
#: are in, on the result model and in its JSON.
_LISTS = {
    "tools/list": ("tools", "tools"),
    "prompts/list": ("prompts", "prompts"),
    "resources/list": ("resources", "resources"),
    "resources/templates/list": ("resource_templates", "resourceTemplates"),
}


class ToolsetGate:
    """Server middleware: the remote server holds every tool, so the
    toolsets of the signed-in token are applied per request (REQ-API-MCP-5)."""

    def __init__(self, provider: StonksOAuthProvider) -> None:
        self._provider = provider
        self.groups: Mapping[str, str] = {}

    def _grant(self) -> Grant | None:
        token = get_access_token()
        return self._provider.grant_for(token.token) if token is not None else None

    def _allows(self, grant: Grant | None, tool: str) -> bool:
        if grant is None:
            return False
        return allowed(tool, self.groups.get(tool), grant.toolsets)

    async def __call__(self, ctx: Any, call_next: Any) -> Any:
        method = ctx.method
        if method == "tools/call":
            name = str((ctx.params or {}).get("name", ""))
            grant = self._grant()
            if not self._allows(grant, name):
                log_tool_call(
                    name if name in self.groups else "unknown",
                    user_id=grant.user_id if grant is not None else None,
                    outcome="refused",
                )
                return CallToolResult(
                    content=[
                        TextContent(
                            type="text",
                            text=f"{name} is not among the tool groups your API token may use "
                            "(the whoami tool shows them).",
                        )
                    ],
                    is_error=True,
                )
            return await call_next(ctx)
        if method == "resources/read" and not self._allows(self._grant(), GATE_TOOL):
            raise MCPError(
                code=INVALID_PARAMS,
                message="Portfolios are not among the tool groups your API token may use.",
            )
        result = await call_next(ctx)
        if method not in _LISTS or result is None:
            return result
        grant = self._grant()
        needs = {p.name: p.tools for p in PROMPTS}

        def keep(name: str) -> bool:
            if method == "tools/list":
                return self._allows(grant, name)
            if method == "prompts/list":
                return all(self._allows(grant, tool) for tool in needs.get(name, ()))
            return self._allows(grant, GATE_TOOL)

        field, key = _LISTS[method]
        # The handler result is a model or, after serialization, a dict.
        if isinstance(result, dict):
            rows = result.get(key) or []
            result = {**result, key: [r for r in rows if keep(str(r.get("name", "")))]}
        elif hasattr(result, field):
            setattr(result, field, [r for r in getattr(result, field) if keep(r.name)])
        return result


def api_whoami(
    api_url: str, *, timeout: float = 30.0, transport: httpx2.AsyncBaseTransport | None = None
) -> WhoAmI:
    """``GET /api/auth/me`` with a token: the user, or None when refused."""

    async def whoami(api_token: str) -> dict[str, Any] | None:
        async with httpx2.AsyncClient(
            base_url=api_url.rstrip("/"), timeout=timeout, transport=transport
        ) as http:
            try:
                resp = await http.get(
                    "/api/auth/me", headers={"Authorization": f"Bearer {api_token}"}
                )
            except (httpx2.TransportError, httpx2.TimeoutException):
                return None
        if resp.status_code != 200:
            return None
        me = resp.json()
        # Only a personal token: a session or the shared token is refused.
        return me if isinstance(me, dict) and me.get("via") == "token" else None

    return whoami


def _allowed_hosts(remote: McpRemoteSettings) -> TransportSecuritySettings:
    hosts = ["127.0.0.1:*", "localhost:*", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    parts = urlsplit(remote.base_url)
    if parts.hostname and parts.hostname not in ("127.0.0.1", "localhost", "::1"):
        hosts += [parts.netloc, f"{parts.hostname}:*"]
        origins += [f"{parts.scheme}://{parts.netloc}"]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=hosts, allowed_origins=origins
    )


def build_remote_app(
    remote: McpRemoteSettings,
    *,
    api_url: str,
    timeout: float = 30.0,
    max_wait_seconds: float = 600.0,
    transport: httpx2.AsyncBaseTransport | None = None,
    whoami: WhoAmI | None = None,
) -> tuple[Any, StonksOAuthProvider]:
    """The ASGI app of the remote MCP and its OAuth provider."""
    provider = StonksOAuthProvider(
        remote, whoami or api_whoami(api_url, timeout=timeout, transport=transport)
    )

    def grant_for_request() -> Grant | None:
        access = get_access_token()
        return provider.grant_for(access.token) if access is not None else None

    def token_for_request() -> str | None:
        grant = grant_for_request()
        return grant.api_token if grant is not None else None

    def user_for_request() -> str | None:
        grant = grant_for_request()
        return grant.user_id if grant is not None else None

    api = RemoteApiClient(api_url, token_for_request, timeout=timeout, transport=transport)
    gate = ToolsetGate(provider)
    base = remote.base_url
    server, groups = build_server_with_groups(
        api,
        max_wait_seconds=max_wait_seconds,
        caller=user_for_request,
        auth_server_provider=provider,
        auth=AuthSettings(
            issuer_url=base,  # type: ignore[arg-type]
            resource_server_url=f"{base}{MCP_PATH}",  # type: ignore[arg-type]
            client_registration_options=ClientRegistrationOptions(enabled=True),
            revocation_options=RevocationOptions(enabled=True),
            # Tokens are only ever issued here, for this server.
            validate_token_resource=False,
        ),
        middleware=[gate],
    )
    gate.groups = groups
    server.custom_route(LOGIN_PATH, methods=["GET", "POST"])(provider.login_page)
    app = server.streamable_http_app(
        streamable_http_path=MCP_PATH,
        stateless_http=True,
        transport_security=_allowed_hosts(remote),
        host=remote.host,
    )
    return PeerGuard(app), provider


def run_remote(
    remote: McpRemoteSettings, *, api_url: str, timeout: float, max_wait_seconds: float
) -> None:
    """Serve until stopped (blocking). Logs go to stderr like stdio's."""
    import uvicorn

    app, _ = build_remote_app(
        remote, api_url=api_url, timeout=timeout, max_wait_seconds=max_wait_seconds
    )
    uvicorn.run(app, host=remote.host, port=remote.port, log_level="warning")
