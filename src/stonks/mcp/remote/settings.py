"""``[mcp.remote]``: the remote MCP server (REQ-API-MCP-22).

No SDK import here: :mod:`stonks.config` loads this model."""

from __future__ import annotations

from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from stonks.mcp.remote.network import is_tailnet_or_loopback_host

_LOOPBACK_NAMES = ("127.0.0.1", "localhost", "::1")


class McpRemoteSettings(BaseModel):
    """Remote MCP over Streamable HTTP with OAuth.

    ``host`` is where the server listens: loopback (the default, put on the
    tailnet with ``tailscale serve``) or the PC's own Tailscale address. A
    LAN or wildcard address is refused, so the server is never reachable
    from the internet or the home network. ``public_url`` is the URL clients
    use; OAuth needs https there unless it is loopback."""

    model_config = ConfigDict(extra="forbid")

    host: str = "127.0.0.1"
    port: int = Field(default=8765, ge=1, le=65535)
    #: e.g. ``https://home-pc.tailnet-name.ts.net`` from ``tailscale serve``.
    #: None: ``http://<host>:<port>``, which only loopback clients can use.
    public_url: str | None = None
    access_token_ttl_seconds: int = Field(default=3600, ge=60, le=86_400)
    refresh_token_ttl_seconds: int = Field(default=30 * 86_400, ge=3600, le=90 * 86_400)
    auth_code_ttl_seconds: int = Field(default=300, ge=30, le=900)
    #: Unfinished sign-ins kept at once; the oldest is dropped past this.
    max_pending_logins: int = Field(default=100, ge=1, le=10_000)

    @field_validator("host")
    @classmethod
    def _host_on_tailnet_or_loopback(cls, value: str) -> str:
        if not is_tailnet_or_loopback_host(value):
            raise ValueError(
                f"[mcp.remote] host {value!r} is not loopback or a Tailscale address "
                "(100.64.0.0/10, fd7a:115c:a1e0::/48); the remote MCP never listens on "
                "the LAN or the internet"
            )
        return value

    @field_validator("public_url")
    @classmethod
    def _public_url_is_safe(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.username or parts.password or parts.query or parts.fragment:
            raise ValueError("[mcp.remote] public_url takes no credentials, query or fragment")
        if not parts.hostname:
            raise ValueError("[mcp.remote] public_url needs a host")
        loopback = parts.hostname in _LOOPBACK_NAMES
        if parts.scheme != "https" and not loopback:
            raise ValueError(
                "[mcp.remote] public_url must be https (tailscale serve gives one) "
                "unless it is a loopback address"
            )
        return value.rstrip("/")

    @model_validator(mode="after")
    def _http_only_on_loopback(self) -> McpRemoteSettings:
        if self.public_url is None and self.host not in _LOOPBACK_NAMES:
            raise ValueError(
                "[mcp.remote] a Tailscale host needs public_url (https), since OAuth refuses "
                "a plain http issuer off loopback"
            )
        return self

    @property
    def base_url(self) -> str:
        if self.public_url:
            return self.public_url
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"http://{host}:{self.port}"
