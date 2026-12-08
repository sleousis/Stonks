"""A tiny HTTP seam over the standard library, faked in every test."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass
class HttpResponse:
    status: int
    body: bytes = b""
    headers: dict[str, str] = field(default_factory=dict)

    def header(self, name: str) -> str | None:
        lowered = name.lower()
        for key, value in self.headers.items():
            if key.lower() == lowered:
                return value
        return None

    def json(self) -> Any:
        return json.loads(self.body.decode("utf-8")) if self.body else None


class HttpUnavailable(ConnectionError):
    """No answer: refused, timed out, DNS, TLS."""


class Http(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: Any = None,
        timeout: float = 10.0,
    ) -> HttpResponse: ...


class UrllibHttp:
    """The real client. Any HTTP status comes back as a response; only a
    missing answer raises :class:`HttpUnavailable`."""

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: dict[str, str] | None = None,
        body: Any = None,
        timeout: float = 10.0,
    ) -> HttpResponse:
        data = None
        all_headers = {"User-Agent": "stonks-deployer", **(headers or {})}
        if body is not None:
            data = json.dumps(body, default=str).encode("utf-8")
            all_headers.setdefault("Content-Type", "application/json")
        req = urllib.request.Request(url, data=data, method=method, headers=all_headers)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return HttpResponse(resp.status, resp.read(), dict(resp.headers.items()))
        except urllib.error.HTTPError as exc:
            return HttpResponse(exc.code, exc.read() or b"", dict(exc.headers.items()))
        except (urllib.error.URLError, OSError, TimeoutError) as exc:
            raise HttpUnavailable(_strip(str(exc))) from None


def _strip(text: str) -> str:
    """Error text without anything that looks like a credential in a URL."""
    return text.split("/bot", 1)[0] if "/bot" in text else text
