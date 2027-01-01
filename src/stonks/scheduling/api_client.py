"""A small synchronous client over the Stonks REST API for the scheduler.

Same rules as the MCP server's :class:`stonks.mcp.client.ApiClient` (the
pattern this follows): the bearer token is only sent over https or to a
loopback host, errors come back as :class:`SchedulerApiError` with the
token scrubbed, and the scheduler never touches the lake. The one addition
is ``trusted_hosts``: plain-http hosts the operator vouches for, such as
the ``api`` service on a private Compose network.

It is synchronous because the scheduler loop is; ``transport`` takes an
``httpx2.MockTransport`` in tests.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

import httpx2

from stonks.api_http import (
    has_credentials,
    host_of,
    problem_code,
    problem_text,
    redact,
    token_may_go_to,
)
from stonks.logging import REQUEST_ID_HEADER, get_logger, new_run_id

_log = get_logger("stonks.scheduling.api_client")


class SchedulerApiError(Exception):
    def __init__(self, message: str, *, status: int | None = None, code: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        #: The API's own error code (``timeout``, ``conflict``), when it gave one.
        self.code = code


class SchedulerApiUnavailableError(SchedulerApiError):
    """The API could not be reached at all."""


class SchedulerApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str | None,
        timeout: float = 30.0,
        trusted_hosts: Iterable[str] = (),
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if has_credentials(base_url):
            raise ValueError("credentials in the API URL are not supported; use STONKS_API_TOKEN")
        if token and not token_may_go_to(base_url, trusted_hosts):
            raise ValueError(
                "refusing to send STONKS_API_TOKEN over plain http to "
                f"{host_of(base_url)!r}; use "
                "https, a loopback URL, or list the host in [scheduler].api_trusted_hosts"
            )
        self.base_url = base_url.rstrip("/")
        self._token = token or None
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        self._http = httpx2.Client(
            base_url=self.base_url, headers=headers, timeout=timeout, transport=transport
        )

    def __repr__(self) -> str:
        return f"SchedulerApiClient({self.base_url!r}, token={'***' if self._token else None})"

    def close(self) -> None:
        self._http.close()

    def redact(self, text: str) -> str:
        return redact(text, self._token)

    def get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        clean = {k: v for k, v in (params or {}).items() if v is not None}
        return self._request("GET", path, params=clean)

    def get_all(self, path: str, params: dict[str, Any] | None = None) -> list[Any]:
        """Every item of a paged list route (``{items, total, limit, offset}``),
        page after page."""
        items: list[Any] = []
        while True:
            page = self.get(path, {**(params or {}), "offset": len(items)})
            items.extend(page["items"])
            if not page["items"] or len(items) >= page["total"]:
                return items

    def post(
        self,
        path: str,
        body: dict[str, Any],
        *,
        key: str | None = None,
        timeout: float | None = None,
    ) -> Any:
        """``key`` is the ``Idempotency-Key``: the same key again gets the
        first answer instead of running twice. ``timeout`` in seconds
        (default: the client's own)."""
        if self._token is None:
            raise SchedulerApiError(
                "STONKS_API_TOKEN is not set: the scheduler starts jobs through the API "
                "and needs the token `stonks serve` was started with"
            )
        extra: dict[str, Any] = {} if timeout is None else {"timeout": timeout}
        return self._request("POST", path, key=key, json=body, **extra)

    def put(self, path: str, body: dict[str, Any]) -> Any:
        return self._request("PUT", path, json=body)

    def delete(self, path: str) -> Any:
        return self._request("DELETE", path)

    def _request(self, method: str, path: str, *, key: str | None = None, **kwargs: Any) -> Any:
        # The API logs its line under this id, so both logs tie together.
        request_id = new_run_id("sched")
        headers = {REQUEST_ID_HEADER: request_id}
        if key is not None:
            headers["Idempotency-Key"] = key
        try:
            resp = self._http.request(method, path, headers=headers, **kwargs)
        except (httpx2.TransportError, httpx2.TimeoutException) as exc:
            raise SchedulerApiUnavailableError(
                f"Stonks API not reachable at {self.base_url} ({type(exc).__name__})"
            ) from None
        if resp.status_code >= 400:
            _log.warning(
                "scheduler.api_error",
                request_id=request_id,
                method=method,
                path=path,
                status=resp.status_code,
            )
            raise SchedulerApiError(
                self.redact(problem_text(resp)), status=resp.status_code, code=problem_code(resp)
            )
        return resp.json() if resp.content else None
