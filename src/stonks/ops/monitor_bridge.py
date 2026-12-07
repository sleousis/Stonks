"""The monitor bridge: container state for the native ``stonks-monitor``.

``python -m stonks.ops.monitor_bridge`` runs in the ``monitoring`` Compose
profile (docs/deploy.md, "Home PC with Compose"). It is the only thing on the
host that sees Docker, and it shows only what a status board needs:

- ``GET /health``      ``{"ok": true, "docker": true|false}`` (never needs a token)
- ``GET /containers``  name, Compose service and project, image, state,
                       status text, health, plus OOM kills, exits and starts
                       counted from Docker events since the bridge started
- ``GET /stats``       per running container: CPU %, memory against its
                       limit, network and block IO, process count

It never calls ``/containers/{id}/json`` (inspect), so container env, where
secrets can sit, never leaves Docker. It talks to the Docker API through the
read-only ``socket-proxy`` on an internal network, keeps only whitelisted
fields, and publishes on ``127.0.0.1`` only. When
``MONITOR_BRIDGE_TOKEN_FILE`` is set, every path but ``/health`` needs
``Authorization: Bearer <token>``.

Standard library only: it runs in the app image with a 64 MB limit.
"""

from __future__ import annotations

import contextlib
import hmac
import http.client
import json
import os
import re
import signal
import sys
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import quote, urlparse

DEFAULT_DOCKER = "tcp://socket-proxy:2375"
DEFAULT_PORT = 8097
_HEX_ID = re.compile(r"^[0-9a-f]{12,64}$")
_HEALTH = re.compile(r"\((healthy|unhealthy|health: starting)\)")
#: Container events counted per container.
_COUNTED = {"start": "starts", "die": "exits", "oom": "oom_kills"}


class DockerUnreachable(Exception):
    """The Docker API (through the socket proxy) did not answer."""


class DockerClient:
    """GET-only client for the few Docker API paths the bridge uses."""

    def __init__(self, url: str = DEFAULT_DOCKER, *, timeout: float = 10.0) -> None:
        parsed = urlparse(url)
        if parsed.scheme not in ("tcp", "http") or not parsed.hostname:
            raise ValueError(f"Docker URL must be tcp://host:port, got {url!r}")
        self.host = parsed.hostname
        self.port = parsed.port or 2375
        self.timeout = timeout

    def _connection(self, timeout: float | None) -> http.client.HTTPConnection:
        return http.client.HTTPConnection(self.host, self.port, timeout=timeout)

    def get(self, path: str) -> Any:
        conn = self._connection(self.timeout)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            body = resp.read()
        except OSError as exc:
            raise DockerUnreachable(str(exc)) from exc
        finally:
            conn.close()
        if resp.status != 200:
            raise DockerUnreachable(f"GET {path.split('?')[0]} returned {resp.status}")
        return json.loads(body) if body.strip().startswith((b"{", b"[")) else body.decode()

    def stream_lines(self, path: str, stop: threading.Event) -> Any:
        """Yield the lines of a streaming response until it ends or ``stop``."""
        conn = self._connection(None)
        try:
            conn.request("GET", path)
            resp = conn.getresponse()
            if resp.status != 200:
                raise DockerUnreachable(f"GET {path.split('?')[0]} returned {resp.status}")
            while not stop.is_set():
                line = resp.readline()
                if not line:
                    return
                yield line
        except OSError as exc:
            raise DockerUnreachable(str(exc)) from exc
        finally:
            conn.close()


def health_from_status(status: str) -> str | None:
    match = _HEALTH.search(status or "")
    if not match:
        return None
    return "starting" if match.group(1) == "health: starting" else match.group(1)


def _summary(raw: Mapping[str, Any]) -> dict[str, Any]:
    labels = raw.get("Labels") or {}
    names = raw.get("Names") or [""]
    status = str(raw.get("Status") or "")
    return {
        "id": str(raw.get("Id", ""))[:12],
        "name": str(names[0]).lstrip("/"),
        "service": labels.get("com.docker.compose.service"),
        "project": labels.get("com.docker.compose.project"),
        "image": raw.get("Image"),
        "state": raw.get("State"),
        "status": status,
        "health": health_from_status(status),
        "created": raw.get("Created"),
    }


def _list_raw(client: DockerClient) -> list[dict[str, Any]]:
    rows = client.get("/containers/json?all=1")
    return rows if isinstance(rows, list) else []


def list_containers(client: DockerClient) -> list[dict[str, Any]]:
    return [_summary(raw) for raw in _list_raw(client)]


def _num(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) else None


def summarise_stats(raw: Mapping[str, Any]) -> dict[str, Any]:
    """Numbers only, from one ``/containers/{id}/stats?stream=false`` answer."""
    cpu = raw.get("cpu_stats") or {}
    pre = raw.get("precpu_stats") or {}
    cpu_total = _num((cpu.get("cpu_usage") or {}).get("total_usage"))
    pre_total = _num((pre.get("cpu_usage") or {}).get("total_usage"))
    sys_now, sys_pre = _num(cpu.get("system_cpu_usage")), _num(pre.get("system_cpu_usage"))
    cpus = (
        cpu.get("online_cpus") or len((cpu.get("cpu_usage") or {}).get("percpu_usage") or []) or 1
    )
    cpu_pct = None
    if None not in (cpu_total, pre_total, sys_now, sys_pre) and sys_now > sys_pre:  # type: ignore[operator]
        cpu_pct = (cpu_total - pre_total) / (sys_now - sys_pre) * cpus * 100.0  # type: ignore[operator]

    mem = raw.get("memory_stats") or {}
    usage = _num(mem.get("usage"))
    cache = (mem.get("stats") or {}).get("inactive_file") or 0
    mem_bytes = int(usage - cache) if usage is not None else None
    limit = _num(mem.get("limit"))
    mem_pct = mem_bytes / limit * 100.0 if mem_bytes is not None and limit else None

    nets = (raw.get("networks") or {}).values()
    blk = (raw.get("blkio_stats") or {}).get("io_service_bytes_recursive") or []
    return {
        "cpu_pct": cpu_pct,
        "mem_bytes": mem_bytes,
        "mem_limit_bytes": int(limit) if limit is not None else None,
        "mem_pct": mem_pct,
        "net_rx_bytes": sum(int(n.get("rx_bytes") or 0) for n in nets),
        "net_tx_bytes": sum(int(n.get("tx_bytes") or 0) for n in nets),
        "block_read_bytes": sum(
            int(b.get("value") or 0) for b in blk if str(b.get("op", "")).lower() == "read"
        ),
        "block_write_bytes": sum(
            int(b.get("value") or 0) for b in blk if str(b.get("op", "")).lower() == "write"
        ),
        "pids": (raw.get("pids_stats") or {}).get("current"),
    }


def container_stats(client: DockerClient, container_id: str) -> dict[str, Any]:
    if not _HEX_ID.match(container_id or ""):
        raise ValueError("container id must be hex")
    raw = client.get(f"/containers/{container_id}/stats?stream=false")
    return summarise_stats(raw if isinstance(raw, dict) else {})


def stats_for_running(client: DockerClient, *, workers: int = 8) -> list[dict[str, Any]]:
    """Stats of every running container, fetched in parallel (each call
    takes about a second: Docker waits for a second CPU sample)."""
    running = [raw for raw in _list_raw(client) if raw.get("State") == "running"]

    def one(raw: dict[str, Any]) -> dict[str, Any] | None:
        summary = _summary(raw)
        try:
            stats = container_stats(client, str(raw.get("Id", "")))
        except (DockerUnreachable, ValueError):
            return None  # it stopped between the list and the stats call
        return {"name": summary["name"], "service": summary["service"], **stats}

    if not running:
        return []
    with ThreadPoolExecutor(max_workers=min(workers, len(running))) as pool:
        return [row for row in pool.map(one, running) if row is not None]


class EventCounter:
    """Starts, exits and OOM kills per container name since the bridge started."""

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._counts: dict[str, dict[str, Any]] = {}
        self.since = clock()

    def feed(self, event: Mapping[str, Any]) -> None:
        if event.get("Type") != "container":
            return
        action = str(event.get("Action") or event.get("status") or "")
        key = _COUNTED.get(action)
        if key is None:
            return
        attrs = (event.get("Actor") or {}).get("Attributes") or {}
        name = str(attrs.get("name") or "")
        if not name:
            return
        with self._lock:
            row = self._counts.setdefault(
                name,
                {
                    "starts": 0,
                    "exits": 0,
                    "oom_kills": 0,
                    "last_exit_code": None,
                    "last_event_at": None,
                },
            )
            row[key] += 1
            row["last_event_at"] = self._clock()
            if action == "die":
                try:
                    row["last_exit_code"] = int(str(attrs.get("exitCode")))
                except (TypeError, ValueError):
                    row["last_exit_code"] = None

    def snapshot(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            return {name: dict(row) for name, row in self._counts.items()}


_EVENTS_PATH = "/events?filters=" + quote(
    json.dumps({"type": ["container"], "event": sorted(_COUNTED)}), safe=""
)


def read_events_once(client: DockerClient, counter: EventCounter, stop: threading.Event) -> None:
    for line in client.stream_lines(_EVENTS_PATH, stop):
        try:
            counter.feed(json.loads(line))
        except ValueError:
            continue


def follow_events(client: DockerClient, counter: EventCounter, stop: threading.Event) -> None:
    """Read Docker events until ``stop``, reconnecting after a drop."""
    while not stop.is_set():
        with contextlib.suppress(DockerUnreachable):
            read_events_once(client, counter, stop)
        stop.wait(5.0)


def read_token(env: Mapping[str, str] | None = None) -> str | None:
    path = (os.environ if env is None else env).get("MONITOR_BRIDGE_TOKEN_FILE", "").strip()
    if not path:
        return None
    with open(path, encoding="utf-8") as fh:
        token = fh.read().strip()
    return token or None


def make_server(
    host: str,
    port: int,
    *,
    client: DockerClient,
    counter: EventCounter,
    token: str | None,
) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        server_version = "stonks-monitor-bridge"
        sys_version = ""

        def log_message(self, *args: Any) -> None:
            return None

        def _send(self, code: int, body: Mapping[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            if token is None:
                return True
            given = self.headers.get("Authorization", "")
            return hmac.compare_digest(given.encode(), f"Bearer {token}".encode())

        def do_GET(self) -> None:
            path = self.path.split("?", 1)[0]
            if path == "/health":
                try:
                    client.get("/_ping")
                    docker = True
                except DockerUnreachable:
                    docker = False
                self._send(200, {"ok": True, "docker": docker})
                return
            if path not in ("/containers", "/stats"):
                self._send(404, {"error": "not found"})
                return
            if not self._authorised():
                self._send(401, {"error": "token required"})
                return
            try:
                if path == "/containers":
                    body = {
                        "containers": list_containers(client),
                        "events": counter.snapshot(),
                        "events_since": counter.since,
                    }
                else:
                    body = {"stats": stats_for_running(client)}
            except DockerUnreachable:
                self._send(502, {"error": "docker unreachable"})
                return
            self._send(200, body)

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    return server


def main(argv: list[str] | None = None) -> int:
    env = os.environ
    client = DockerClient(env.get("MONITOR_BRIDGE_DOCKER", DEFAULT_DOCKER))
    counter = EventCounter()
    stop = threading.Event()
    threading.Thread(
        target=follow_events, args=(client, counter, stop), name="docker-events", daemon=True
    ).start()
    server = make_server(
        env.get("MONITOR_BRIDGE_HOST", "0.0.0.0"),
        int(env.get("MONITOR_BRIDGE_PORT", DEFAULT_PORT)),
        client=client,
        counter=counter,
        token=read_token(env),
    )

    def _stop(signum: int, frame: Any) -> None:
        stop.set()
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    sys.stderr.write(f"monitor bridge on port {server.server_address[1]}\n")
    server.serve_forever()
    server.server_close()
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
