"""Where the Platform view reads from: the :class:`PlatformSource` seam and
its HTTP implementation over the monitor's token routes (``/detail``,
``/history``, ``/logs``; docs/monitoring.md).

Standard library only, with no proxy: the monitor sits on loopback, and a
system proxy must never see its token.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from abc import ABC, abstractmethod
from typing import Any

__all__ = [
    "HttpPlatformSource",
    "MonitorRefused",
    "MonitorUnreachable",
    "PlatformSource",
]

MAX_BODY_BYTES = 4 * 1024 * 1024


class MonitorUnreachable(RuntimeError):
    """The monitor is not set up, does not answer, or answered nonsense."""


class MonitorRefused(RuntimeError):
    """The monitor answered but refused the token (401) or has none (503)."""


class PlatformSource(ABC):
    @abstractmethod
    def detail(self) -> dict[str, Any]:
        """The monitor's ``/detail``: board with reasons, readings, sources."""

    @abstractmethod
    def history(self, key: str, hours: float) -> list[list[float]]:
        """``[[epoch, value], ...]`` for one metric over the last ``hours``."""

    @abstractmethod
    def logs(self, file: str, level: str | None, limit: int) -> list[str]:
        """A native log file's last lines, redacted by the monitor."""


_NO_PROXY = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class HttpPlatformSource(PlatformSource):
    def __init__(self, base_url: str, token: str, timeout: float) -> None:
        self.base_url = base_url.rstrip("/")
        self._token = token
        self.timeout = timeout

    def _get(self, path: str, query: dict[str, Any] | None = None) -> Any:
        url = self.base_url + path
        if query:
            url += "?" + urllib.parse.urlencode(query)
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "Authorization": f"Bearer {self._token}"},
        )
        try:
            with _NO_PROXY.open(request, timeout=self.timeout) as response:
                body = response.read(MAX_BODY_BYTES)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403, 503):
                raise MonitorRefused(f"the monitor answered {exc.code}") from None
            raise MonitorUnreachable(f"the monitor answered {exc.code}") from None
        except (OSError, ValueError) as exc:
            # The message never carries the URL's query or the token.
            raise MonitorUnreachable(type(exc).__name__) from None
        try:
            return json.loads(body.decode("utf-8"))
        except ValueError:
            raise MonitorUnreachable("the monitor sent no JSON") from None

    def detail(self) -> dict[str, Any]:
        body = self._get("/detail")
        if not isinstance(body, dict):
            raise MonitorUnreachable("the monitor sent an odd answer")
        return body

    def history(self, key: str, hours: float) -> list[list[float]]:
        body = self._get("/history", {"key": key, "hours": f"{hours:g}"})
        points = body.get("points") if isinstance(body, dict) else None
        return points if isinstance(points, list) else []

    def logs(self, file: str, level: str | None, limit: int) -> list[str]:
        query: dict[str, Any] = {"file": file, "limit": limit}
        if level:
            query["level"] = level
        try:
            body = self._get("/logs", query)
        except MonitorUnreachable as exc:
            if "404" in str(exc):
                return []
            raise
        lines = body.get("lines") if isinstance(body, dict) else None
        return [str(x) for x in lines] if isinstance(lines, list) else []
