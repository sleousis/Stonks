"""The API client of the remote MCP: one shared HTTP pool, one token per
request. Each MCP request carries an OAuth access token; it maps to the
personal Stonks API token its user signed in with, so every tool acts as
that user (REQ-API-MCP-3 holds remotely too)."""

from __future__ import annotations

from collections.abc import Callable

import httpx2

from stonks.api_http import redact, token_may_go_to
from stonks.mcp.client import ApiClient, ApiError


class RemoteApiClient(ApiClient):
    """An :class:`ApiClient` whose bearer token is looked up per request.

    ``token_for_request`` returns the personal token of the user behind the
    current MCP request (None outside one). The API must be https or on
    loopback, since every request carries a token."""

    def __init__(
        self,
        base_url: str,
        token_for_request: Callable[[], str | None],
        *,
        timeout: float = 30.0,
        transport: httpx2.AsyncBaseTransport | None = None,
    ) -> None:
        super().__init__(base_url, token=None, timeout=timeout, transport=transport)
        if not token_may_go_to(self.base_url):
            raise ValueError(
                f"refusing to send user tokens over plain http to {self.base_url!r}; "
                "use https or a loopback api_url"
            )
        self._token_for_request = token_for_request

    def __repr__(self) -> str:
        return f"RemoteApiClient(base_url={self.base_url!r})"

    @property
    def has_token(self) -> bool:
        return self._token_for_request() is not None

    def redact(self, text: str) -> str:
        return redact(text, self._token_for_request())

    def _request_headers(self) -> dict[str, str]:
        token = self._token_for_request()
        if token is None:
            raise ApiError("not signed in: reconnect the MCP client to sign in again", status=401)
        return {"Authorization": f"Bearer {token}"}

    def _unreachable(self, why: str) -> str:
        return f"Stonks API not reachable ({why}). Is `stonks serve` running?"
