"""The monitor's HTTP routes (standard library server, loopback only).

- ``GET /health``: open, ``{"status": "ok"}`` only.
- ``GET /board``: token. The coarse public-safe board for the status page.
- ``GET /detail``: token. Every reading and why each part has its state.
- ``GET /history``: token. ``?key=<metric>&hours=<n>``; no key lists keys.
- ``GET /logs``: token. ``?file=<name>`` (native) or ``?service=<name>``
  (a container, through the bridge), ``&level=error|warning&limit=<n>``.
  Lines are redacted before they leave.

With no token configured every route but ``/health`` answers 503: the
board is never served open. Only GET is allowed: nothing here changes
anything.
"""

from __future__ import annotations

import hmac
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from stonks.platform_monitor.board import board_json
from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.fetch import get_json
from stonks.platform_monitor.redact import redact
from stonks.platform_monitor.sources.logs import LogsSource, line_level
from stonks.platform_monitor.store import HistoryStore

__all__ = ["MonitorServer", "make_server", "serve_in_thread"]

log = logging.getLogger("stonks.platform_monitor.server")

MAX_LOG_LINES = 500


class MonitorServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        collector: Collector,
        token: str | None,
        store: HistoryStore | None,
        get: Any = None,
        bridge_token: str | None = None,
    ) -> None:
        super().__init__(address, _Handler)
        self.collector = collector
        self.token = token
        self.store = store
        self.get = get or get_json
        self.bridge_token = bridge_token
        self.secrets: tuple[str, ...] = tuple(t for t in (token, bridge_token) if t)


def make_server(
    collector: Collector,
    token: str | None,
    store: HistoryStore | None,
    get: Any = None,
    bridge_token: str | None = None,
) -> MonitorServer:
    s = collector.settings
    return MonitorServer((s.bind_host, s.port), collector, token, store, get, bridge_token)


def serve_in_thread(server: MonitorServer) -> threading.Thread:
    thread = threading.Thread(target=server.serve_forever, name="monitor-http", daemon=True)
    thread.start()
    return thread


class _Handler(BaseHTTPRequestHandler):
    server: MonitorServer
    server_version = "stonks-monitor"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        # Paths only: query strings and headers are never logged.
        log.debug("request %s", urlsplit(self.path).path)

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(data)

    def _authorized(self) -> bool:
        token = self.server.token
        if token is None:
            self._send(503, {"error": "the monitor has no token set"})
            return False
        header = self.headers.get("Authorization", "")
        scheme, _, given = header.partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            given.strip().encode("utf-8"), token.encode("utf-8")
        ):
            self._send(401, {"error": "a bearer token is needed"})
            return False
        return True

    def _refuse(self) -> None:
        self._send(405, {"error": "read only"})

    do_POST = do_PUT = do_PATCH = do_DELETE = _refuse

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        route = parts.path.rstrip("/") or "/"
        try:
            if route == "/health":
                self._send(200, {"status": "ok"})
                return
            if route not in ("/board", "/detail", "/history", "/logs"):
                self._send(404, {"error": "not found"})
                return
            if not self._authorized():
                return
            if route == "/board":
                collector = self.server.collector
                self._send(200, board_json(collector.parts_now(), collector.clock()))
            elif route == "/detail":
                self._send(200, self._detail())
            elif route == "/history":
                self._history(query)
            else:
                self._logs(query)
        except Exception:
            log.exception("route failed")
            self._send(500, {"error": "internal error"})

    def _detail(self) -> dict[str, Any]:
        collector = self.server.collector
        snap = collector.snapshot()
        now = collector.clock()
        parts = collector.parts_now()
        board = board_json(parts, now)
        for key, part in parts.items():
            board["components"][key]["reasons"] = list(part.reasons)
        readings = {}
        for key, reading in snap.readings.items():
            data = reading.to_json()
            if data["error"]:
                data["error"] = redact(str(data["error"]), self.server.secrets)
            readings[key] = data
        return {"board": board, "readings": readings, "sources": snap.enabled}

    def _history(self, query: dict[str, str]) -> None:
        store = self.server.store
        if store is None:
            self._send(404, {"error": "no history kept"})
            return
        key = query.get("key")
        if not key:
            self._send(200, {"keys": store.keys()})
            return
        try:
            hours = min(max(float(query.get("hours", "24")), 0.1), 24 * 30)
        except ValueError:
            self._send(400, {"error": "hours must be a number"})
            return
        now = self.server.collector.clock()
        points = store.series(key, now - hours * 3600, now)
        self._send(200, {"key": key, "points": [[round(t, 1), v] for t, v in points]})

    def _logs(self, query: dict[str, str]) -> None:
        level = query.get("level")
        if level not in (None, "error", "warning"):
            self._send(400, {"error": "level is error or warning"})
            return
        try:
            limit = min(max(int(query.get("limit", "200")), 1), MAX_LOG_LINES)
        except ValueError:
            self._send(400, {"error": "limit must be a number"})
            return
        secrets = self.server.secrets
        name = query.get("file")
        service = query.get("service")
        if name:
            source = self.server.collector.sources.get("logs")
            if not isinstance(source, LogsSource):
                self._send(404, {"error": "no log files watched"})
                return
            lines = source.tail(name, level=level, limit=limit)
            self._send(200, {"file": name, "lines": [redact(x, secrets) for x in lines]})
            return
        if service:
            bridge = self.server.collector.settings.bridge_url
            if bridge is None:
                self._send(404, {"error": "no containers here"})
                return
            url = f"{bridge.rstrip('/')}/logs?service={quote(service)}&tail={limit}"
            headers = (
                {"Authorization": f"Bearer {self.server.bridge_token}"}
                if self.server.bridge_token
                else {}
            )
            try:
                body = self.server.get(
                    url, self.server.collector.settings.source_timeout_seconds, headers
                )
            except (OSError, ValueError):
                self._send(502, {"error": "the bridge did not answer"})
                return
            raw = body.get("lines", []) if isinstance(body, dict) else []
            lines = [redact(str(x), secrets) for x in raw if isinstance(x, str)]
            if level is not None:
                lines = [x for x in lines if line_level(x) == level]
            self._send(200, {"service": service, "lines": lines[-limit:]})
            return
        self._send(400, {"error": "name a file or a service"})
