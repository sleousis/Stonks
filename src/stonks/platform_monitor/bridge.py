"""``monitor-bridge``: a tiny relay inside the WSL VM between Docker and the
native monitor (compose ``monitoring`` profile).

It reads Docker through the read-only socket proxy and serves only:

- ``GET /health``: ``{"status": "ok", "now": <epoch>}`` (the VM clock, for
  the skew check);
- ``GET /containers``: per compose service its state, health, CPU, RAM
  against its limit, network and block IO counters, PIDs, image and the
  lifecycle events (start, die with exit code, OOM) of the last 24 hours;
- ``GET /logs?service=<name>&tail=<n>``: the redacted last lines of one
  service, only with the bridge token (``STONKS_MONITOR_BRIDGE_TOKEN``).

It never calls ``docker inspect`` and never forwards an environment, a
command line, a mount or a label it was not asked for: every field is
copied from an allow list (fix 3 of the containers plan). Docker calls used:
``/containers/json``, ``/containers/{id}/stats``, ``/containers/{id}/logs``
and ``/events``, all GET.

Settings come from the environment:
``STONKS_BRIDGE_PROXY_URL`` (default ``http://socket-proxy:2375``),
``STONKS_BRIDGE_PROJECT`` (default ``stonks``), ``STONKS_BRIDGE_BIND``
(default ``0.0.0.0``, the container's own interface) and
``STONKS_BRIDGE_PORT`` (default ``8097``).
"""

from __future__ import annotations

import hmac
import json
import logging
import os
import re
import threading
import time
import urllib.request
from collections import deque
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, quote, urlsplit

from stonks.platform_monitor.redact import redact
from stonks.platform_monitor.settings import BRIDGE_TOKEN_ENV

__all__ = ["BRIDGE_TOKEN_ENV", "Bridge", "BridgeServer", "demux_logs", "parse_status"]

log = logging.getLogger("stonks.platform_monitor.bridge")

EVENT_KEEP_SECONDS = 86400.0
MAX_EVENTS = 2000
MAX_TAIL = 500

_EXITED = re.compile(r"^Exited \((\d+)\)")

#: ``(path, timeout) -> bytes`` against the Docker API.
type DockerGet = Callable[[str, float], bytes]


def parse_status(status: str) -> tuple[str | None, int | None]:
    """Health and exit code from Docker's status text
    (``Up 2 hours (healthy)``, ``Exited (137) 5 minutes ago``)."""
    health = None
    if "(healthy)" in status:
        health = "healthy"
    elif "(unhealthy)" in status:
        health = "unhealthy"
    elif "(health: starting)" in status:
        health = "starting"
    match = _EXITED.match(status)
    return health, int(match.group(1)) if match else None


def demux_logs(data: bytes) -> list[str]:
    """Docker's log stream for a container without a TTY: 8-byte frame
    headers (stream, 0, 0, 0, size big-endian) then the payload. Plain text
    (a TTY container) is returned as is."""
    out = bytearray()
    i = 0
    framed = len(data) >= 8 and data[0] in (0, 1, 2) and data[1:4] == b"\x00\x00\x00"
    if not framed:
        out = bytearray(data)
    else:
        while i + 8 <= len(data):
            size = int.from_bytes(data[i + 4 : i + 8], "big")
            out += data[i + 8 : i + 8 + size]
            i += 8 + size
    return [line for line in out.decode("utf-8", errors="replace").splitlines() if line.strip()]


def _http_get(base: str) -> DockerGet:
    def get(path: str, timeout: float) -> bytes:
        with urllib.request.urlopen(base.rstrip("/") + path, timeout=timeout) as response:
            return response.read(8 * 1024 * 1024)

    return get


def _cpu_pct(stats: dict[str, Any]) -> float | None:
    try:
        cpu = stats["cpu_stats"]
        pre = stats["precpu_stats"]
        delta = cpu["cpu_usage"]["total_usage"] - pre["cpu_usage"]["total_usage"]
        system = cpu["system_cpu_usage"] - pre["system_cpu_usage"]
        cpus = cpu.get("online_cpus") or len(cpu["cpu_usage"].get("percpu_usage") or []) or 1
    except (KeyError, TypeError):
        return None
    if system <= 0 or delta < 0:
        return None
    return 100.0 * delta / system * cpus


def _sum(rows: Any, key: str) -> float | None:
    if not isinstance(rows, list):
        return None
    return float(
        sum(
            int(r.get("value", 0))
            for r in rows
            if isinstance(r, dict) and r.get("op", "").lower() == key
        )
    )


def _stats_fields(stats: dict[str, Any]) -> dict[str, Any]:
    mem = stats.get("memory_stats") or {}
    usage = mem.get("usage")
    cache = (mem.get("stats") or {}).get("inactive_file", 0)
    nets = stats.get("networks") or {}
    blk = (stats.get("blkio_stats") or {}).get("io_service_bytes_recursive")
    return {
        "cpu_pct": _cpu_pct(stats),
        "mem_bytes": None if usage is None else max(int(usage) - int(cache or 0), 0),
        "mem_limit_bytes": mem.get("limit"),
        "net_rx_bytes": float(sum(int(n.get("rx_bytes", 0)) for n in nets.values()))
        if nets
        else None,
        "net_tx_bytes": float(sum(int(n.get("tx_bytes", 0)) for n in nets.values()))
        if nets
        else None,
        "blk_read_bytes": _sum(blk, "read"),
        "blk_write_bytes": _sum(blk, "write"),
        "pids": (stats.get("pids_stats") or {}).get("current"),
    }


class Bridge:
    def __init__(
        self,
        docker_get: DockerGet,
        project: str = "stonks",
        timeout: float = 5.0,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.docker_get = docker_get
        self.project = project
        self.timeout = timeout
        self.clock = clock
        self._events: deque[dict[str, Any]] = deque(maxlen=MAX_EVENTS)
        self._events_until: float | None = None
        self._started: dict[str, float] = {}
        self._lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=8, thread_name_prefix="bridge-stats")

    def _json(self, path: str) -> Any:
        return json.loads(self.docker_get(path, self.timeout).decode("utf-8"))

    def _label_filter(self, extra: dict[str, list[str]] | None = None) -> str:
        filters = {"label": [f"com.docker.compose.project={self.project}"], **(extra or {})}
        return quote(json.dumps(filters, separators=(",", ":")))

    def _list(self) -> list[dict[str, Any]]:
        rows = self._json(f"/containers/json?all=1&filters={self._label_filter()}")
        return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []

    def _poll_events(self, now: float) -> None:
        since = self._events_until if self._events_until is not None else now - EVENT_KEEP_SECONDS
        until = int(now)
        if until <= int(since):
            return
        extra = {"type": ["container"], "event": ["start", "die", "oom"]}
        raw = self.docker_get(
            f"/events?since={int(since)}&until={until}&filters={self._label_filter(extra)}",
            self.timeout,
        )
        with self._lock:
            for line in raw.decode("utf-8", errors="replace").splitlines():
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                attrs = (event.get("Actor") or {}).get("Attributes") or {}
                service = attrs.get("com.docker.compose.service")
                kind = event.get("Action") or event.get("status")
                if not service or kind not in ("start", "die", "oom"):
                    continue
                at = float(event.get("time") or now)
                code = attrs.get("exitCode")
                self._events.append(
                    {
                        "service": service,
                        "kind": kind,
                        "at": at,
                        "exit_code": int(code) if code not in (None, "") else None,
                    }
                )
                if kind == "start":
                    self._started[service] = at
            while self._events and self._events[0]["at"] < now - EVENT_KEEP_SECONDS:
                self._events.popleft()
            self._events_until = float(until)

    def containers(self) -> dict[str, Any]:
        now = self.clock()
        try:
            self._poll_events(now)
        except (OSError, ValueError):
            log.warning("events read failed")
        rows = self._list()
        running = [r for r in rows if r.get("State") == "running"]
        stats = dict(
            zip(
                [r["Id"] for r in running],
                self._pool.map(self._stats, [r["Id"] for r in running]),
                strict=True,
            )
        )
        out: list[dict[str, Any]] = []
        for row in rows:
            labels = row.get("Labels") or {}
            service = labels.get("com.docker.compose.service")
            if not service:
                continue
            health, exit_code = parse_status(str(row.get("Status") or ""))
            item: dict[str, Any] = {
                "service": service,
                "state": row.get("State"),
                "health": health,
                "exit_code": exit_code,
                "image": row.get("Image"),
                "uptime_seconds": None,
            }
            started = self._started.get(service)
            if row.get("State") == "running" and started is not None:
                item["uptime_seconds"] = max(now - started, 0.0)
            item.update(stats.get(row.get("Id"), {}) or {})
            out.append(item)
        with self._lock:
            events = list(self._events)
        return {"now": now, "project": self.project, "containers": out, "events": events}

    def _stats(self, cid: str) -> dict[str, Any]:
        try:
            data = self._json(f"/containers/{quote(cid)}/stats?stream=false")
        except (OSError, ValueError):
            return {}
        return _stats_fields(data) if isinstance(data, dict) else {}

    def logs(self, service: str, tail: int) -> list[str]:
        for row in self._list():
            if (row.get("Labels") or {}).get("com.docker.compose.service") == service:
                raw = self.docker_get(
                    f"/containers/{quote(row['Id'])}/logs?stdout=1&stderr=1&tail={tail}",
                    self.timeout,
                )
                return [redact(line[:2000]) for line in demux_logs(raw)][-tail:]
        return []


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], bridge: Bridge, token: str | None) -> None:
        super().__init__(address, _BridgeHandler)
        self.bridge = bridge
        self.token = token


class _BridgeHandler(BaseHTTPRequestHandler):
    server: BridgeServer
    server_version = "stonks-monitor-bridge"
    sys_version = ""

    def log_message(self, format: str, *args: Any) -> None:
        log.debug("request %s", urlsplit(self.path).path)

    def _send(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _refuse(self) -> None:
        self._send(405, {"error": "read only"})

    do_POST = do_PUT = do_PATCH = do_DELETE = _refuse

    def do_GET(self) -> None:
        parts = urlsplit(self.path)
        query = {k: v[-1] for k, v in parse_qs(parts.query).items()}
        route = parts.path.rstrip("/") or "/"
        try:
            if route == "/health":
                self._send(200, {"status": "ok", "now": self.server.bridge.clock()})
            elif route == "/containers":
                self._send(200, self.server.bridge.containers())
            elif route == "/logs":
                self._logs(query)
            else:
                self._send(404, {"error": "not found"})
        except (OSError, ValueError):
            self._send(502, {"error": "docker did not answer"})
        except Exception:
            log.exception("route failed")
            self._send(500, {"error": "internal error"})

    def _logs(self, query: dict[str, str]) -> None:
        token = self.server.token
        if token is None:
            self._send(503, {"error": "the bridge has no token set"})
            return
        scheme, _, given = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not hmac.compare_digest(
            given.strip().encode("utf-8"), token.encode("utf-8")
        ):
            self._send(401, {"error": "a bearer token is needed"})
            return
        service = query.get("service", "")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,63}", service):
            self._send(400, {"error": "name a service"})
            return
        try:
            tail = min(max(int(query.get("tail", "200")), 1), MAX_TAIL)
        except ValueError:
            self._send(400, {"error": "tail must be a number"})
            return
        self._send(200, {"service": service, "lines": self.server.bridge.logs(service, tail)})


def bridge_from_env(environ: dict[str, str] | None = None) -> tuple[BridgeServer, Bridge]:
    env = os.environ if environ is None else environ
    bridge = Bridge(
        _http_get(env.get("STONKS_BRIDGE_PROXY_URL", "http://socket-proxy:2375")),
        project=env.get("STONKS_BRIDGE_PROJECT", "stonks"),
    )
    token = env.get(BRIDGE_TOKEN_ENV, "").strip() or None
    address = (env.get("STONKS_BRIDGE_BIND", "0.0.0.0"), int(env.get("STONKS_BRIDGE_PORT", "8097")))
    return BridgeServer(address, bridge, token), bridge
