"""The HTTP side of a remote lab worker: ``/api/lab/worker/*`` (14.9).

Same rules as the scheduler's client (:mod:`stonks.scheduling.api_client`):
the token goes only over https, to a loopback host, or to a plain-http host
the operator lists (``STONKS_API_TRUSTED_HOSTS``, e.g. a Tailscale name on
a trusted network), and errors come back with the token scrubbed. ``http``
takes any ``httpx2.Client``, such as FastAPI's ``TestClient`` in tests.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx2

from stonks.api_http import has_credentials, host_of, problem_text, redact, token_may_go_to
from stonks.logging import REQUEST_ID_HEADER, get_logger, new_run_id

_log = get_logger("stonks.lab.offload.api_client")

#: The env var that holds the worker's ``lab_worker`` API token.
TOKEN_ENV = "STONKS_LAB_WORKER_TOKEN"
_PREFIX = "/api/lab/worker"


class LabWorkerApiError(Exception):
    def __init__(self, message: str, *, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status

    @property
    def may_pass(self) -> bool:
        """Whether the same request can still succeed later: the API is
        down, starting or busy, or the token has to be renewed."""
        return self.status is None or self.status in (401, 403, 408, 425, 429) or self.status >= 500


class LabWorkerApiUnavailable(LabWorkerApiError):
    """The API could not be reached at all."""


class LabWorkerApiClient:
    def __init__(
        self,
        base_url: str,
        *,
        token: str,
        timeout: float = 60.0,
        trusted_hosts: Iterable[str] = (),
        http: httpx2.Client | None = None,
    ) -> None:
        if not token:
            raise ValueError(f"a remote lab worker needs its API token in {TOKEN_ENV}")
        parts = urlsplit(base_url)
        if has_credentials(base_url):
            raise ValueError(f"credentials in the API URL are not supported; use {TOKEN_ENV}")
        if parts.scheme not in ("http", "https"):
            raise ValueError(f"the API URL must be http(s), got {base_url!r}")
        if not token_may_go_to(base_url, trusted_hosts):
            raise ValueError(
                f"refusing to send the lab worker token over plain http to {host_of(base_url)!r}; use "
                "https, a loopback URL, or list the host in STONKS_API_TRUSTED_HOSTS"
            )
        self.base_url = base_url.rstrip("/")
        self._token = token
        self._auth = {"Authorization": f"Bearer {token}"}
        self._http = http or httpx2.Client(base_url=self.base_url, timeout=timeout)

    def __repr__(self) -> str:
        return f"LabWorkerApiClient({self.base_url!r}, token=***)"

    def close(self) -> None:
        self._http.close()

    def redact(self, text: str) -> str:
        return redact(text, self._token)

    # ---- routes ------------------------------------------------------------------

    def register(self, worker_id: str, *, host: str, pid: int, cpus: int) -> dict[str, Any]:
        body = {"worker_id": worker_id, "host": host, "pid": pid, "cpus": cpus}
        return self._post("/register", body)

    def claim(self, worker_id: str) -> dict[str, Any] | None:
        return self._post("/claim", {"worker_id": worker_id}).get("job")

    def heartbeat(
        self,
        job_id: str,
        worker_id: str,
        *,
        progress: float,
        message: str | None,
        progress_tree: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Keep the lease; ``progress_tree`` is the job's progress document."""
        body: dict[str, Any] = {"worker_id": worker_id, "progress": progress, "message": message}
        if progress_tree is not None:
            body["progress_tree"] = progress_tree
        return self._post(f"/jobs/{job_id}/heartbeat", body)

    def complete(self, job_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return self._post(f"/jobs/{job_id}/complete", body)

    def release(self, job_id: str, worker_id: str) -> dict[str, Any]:
        return self._post(f"/jobs/{job_id}/release", {"worker_id": worker_id})

    def stop(self, worker_id: str) -> dict[str, Any]:
        return self._post("/stop", {"worker_id": worker_id})

    @contextmanager
    def snapshot(self, name: str) -> Iterator[Iterator[bytes]]:
        """The tar bytes of snapshot ``name``, streamed."""
        path = f"/snapshots/{name}"
        headers = self._headers()
        try:
            with self._http.stream("GET", f"{_PREFIX}{path}", headers=headers) as r:
                if r.status_code >= 400:
                    r.read()
                    raise self._refused(r, "GET", path, headers)
                yield r.iter_bytes()
        except (httpx2.TransportError, httpx2.TimeoutException) as exc:
            raise LabWorkerApiUnavailable(
                f"Stonks API not reachable at {self.base_url} ({type(exc).__name__})"
            ) from None

    # ---- internals ---------------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        # The API logs its line under this id, so both logs tie together.
        return {**self._auth, REQUEST_ID_HEADER: new_run_id("labw")}

    def _refused(
        self, resp: httpx2.Response, method: str, path: str, headers: dict[str, str]
    ) -> LabWorkerApiError:
        _log.warning(
            "lab_worker.api_error",
            request_id=headers[REQUEST_ID_HEADER],
            method=method,
            path=f"{_PREFIX}{path}",
            status=resp.status_code,
        )
        return LabWorkerApiError(self.redact(problem_text(resp)), status=resp.status_code)

    def _post(self, path: str, body: dict[str, Any]) -> Any:
        headers = self._headers()
        try:
            resp = self._http.request("POST", f"{_PREFIX}{path}", json=body, headers=headers)
        except (httpx2.TransportError, httpx2.TimeoutException) as exc:
            raise LabWorkerApiUnavailable(
                f"Stonks API not reachable at {self.base_url} ({type(exc).__name__})"
            ) from None
        if resp.status_code >= 400:
            raise self._refused(resp, "POST", path, headers)
        return resp.json() if resp.content else {}
