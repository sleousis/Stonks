"""monitor-bridge: only allow-listed fields leave it, never an environment
or anything from ``docker inspect``, and container logs need its token."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from typing import Any

import pytest

from stonks.platform_monitor.bridge import Bridge, BridgeServer, demux_logs, parse_status

SECRET = "FAKE-SECRET-VALUE-0123456789"
TOKEN = "bridge-token-" + "q" * 24
NOW = 1_796_000_000.0

LIST = [
    {
        "Id": "abc123",
        "Names": ["/stonks-api-1"],
        "Image": "ghcr.io/x/stonks:sha-1",
        "State": "running",
        "Status": "Up 2 hours (healthy)",
        "Labels": {
            "com.docker.compose.project": "stonks",
            "com.docker.compose.service": "api",
            "secret.label": SECRET,
        },
        "Env": [f"STONKS_EODHD_API_KEY={SECRET}"],
        "Command": f"stonks serve --token {SECRET}",
        "Mounts": [{"Source": "/srv/stonks/data"}],
    },
    {
        "Id": "def456",
        "Image": "ghcr.io/x/stonks:sha-1",
        "State": "exited",
        "Status": "Exited (137) 5 minutes ago",
        "Labels": {
            "com.docker.compose.project": "stonks",
            "com.docker.compose.service": "lab-worker",
        },
    },
]

STATS = {
    "cpu_stats": {
        "cpu_usage": {"total_usage": 2_000},
        "system_cpu_usage": 20_000,
        "online_cpus": 4,
    },
    "precpu_stats": {"cpu_usage": {"total_usage": 1_000}, "system_cpu_usage": 10_000},
    "memory_stats": {"usage": 600, "limit": 1000, "stats": {"inactive_file": 100}},
    "networks": {"eth0": {"rx_bytes": 10, "tx_bytes": 20}, "eth1": {"rx_bytes": 5, "tx_bytes": 5}},
    "blkio_stats": {
        "io_service_bytes_recursive": [{"op": "read", "value": 7}, {"op": "write", "value": 9}]
    },
    "pids_stats": {"current": 12},
    "Config": {"Env": [f"KEY={SECRET}"]},
}

EVENTS = "\n".join(
    json.dumps(e)
    for e in [
        {
            "Action": "start",
            "time": NOW - 100,
            "Actor": {"Attributes": {"com.docker.compose.service": "api", "secret": SECRET}},
        },
        {
            "Action": "die",
            "time": NOW - 200,
            "Actor": {"Attributes": {"com.docker.compose.service": "api", "exitCode": "137"}},
        },
        {
            "Action": "oom",
            "time": NOW - 210,
            "Actor": {"Attributes": {"com.docker.compose.service": "api"}},
        },
        {
            "Action": "exec_start",
            "time": NOW,
            "Actor": {"Attributes": {"com.docker.compose.service": "api"}},
        },
    ]
)


def _frame(stream: int, text: str) -> bytes:
    payload = text.encode()
    return bytes([stream, 0, 0, 0]) + len(payload).to_bytes(4, "big") + payload


class FakeDocker:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def __call__(self, path: str, timeout: float) -> bytes:
        self.paths.append(path)
        if path.startswith("/containers/json"):
            return json.dumps(LIST).encode()
        if path.startswith("/events"):
            return EVENTS.encode()
        if "/stats" in path:
            return json.dumps(STATS).encode()
        if "/logs" in path:
            return _frame(1, f"line one token={SECRET}\n") + _frame(2, "ERROR two\n")
        raise AssertionError(f"unexpected Docker call {path}")


def _bridge() -> tuple[Bridge, FakeDocker]:
    docker = FakeDocker()
    return Bridge(docker, project="stonks", clock=lambda: NOW), docker


def test_status_text_gives_health_and_exit_code():
    assert parse_status("Up 2 hours (healthy)") == ("healthy", None)
    assert parse_status("Up 3 seconds (health: starting)") == ("starting", None)
    assert parse_status("Up 1 minute (unhealthy)") == ("unhealthy", None)
    assert parse_status("Exited (137) 5 minutes ago") == (None, 137)
    assert parse_status("Restarting (1) 2 seconds ago") == (None, None)


def test_framed_and_plain_logs_are_split_into_lines():
    assert demux_logs(_frame(1, "a\nb\n") + _frame(2, "c\n")) == ["a", "b", "c"]
    assert demux_logs(b"plain\ntext\n") == ["plain", "text"]


def test_the_containers_answer_holds_allow_listed_fields_only():
    bridge, docker = _bridge()
    body = bridge.containers()
    text = json.dumps(body)
    assert SECRET not in text
    for word in ("Env", "Command", "Mounts", "Labels", "Config", "/srv/stonks"):
        assert word not in text
    api = next(c for c in body["containers"] if c["service"] == "api")
    assert set(api) == {
        "service", "state", "health", "exit_code", "image", "uptime_seconds", "cpu_pct",
        "mem_bytes", "mem_limit_bytes", "net_rx_bytes", "net_tx_bytes", "blk_read_bytes",
        "blk_write_bytes", "pids",
    }  # fmt: skip
    assert api["health"] == "healthy"
    assert api["cpu_pct"] == pytest.approx(40.0)
    assert api["mem_bytes"] == 500
    assert api["net_rx_bytes"] == 15
    assert api["blk_write_bytes"] == 9
    assert api["uptime_seconds"] == pytest.approx(100.0)
    worker = next(c for c in body["containers"] if c["service"] == "lab-worker")
    assert worker["exit_code"] == 137
    assert body["now"] == NOW


def test_only_list_stats_and_events_are_called_never_inspect():
    bridge, docker = _bridge()
    bridge.containers()
    for path in docker.paths:
        assert path.startswith(("/containers/json", "/events")) or path.endswith(
            "/stats?stream=false"
        )
    assert not any(
        p.rstrip("/").endswith("/json") and p.startswith("/containers/abc") for p in docker.paths
    )


def test_lifecycle_events_are_kept_and_unrelated_ones_dropped():
    bridge, _ = _bridge()
    events = bridge.containers()["events"]
    assert [(e["kind"], e["exit_code"]) for e in events] == [
        ("start", None),
        ("die", 137),
        ("oom", None),
    ]
    assert all(set(e) == {"service", "kind", "at", "exit_code"} for e in events)


def test_events_are_read_once_per_window():
    bridge, docker = _bridge()
    bridge.containers()
    bridge.containers()  # same second: no new window
    assert sum(p.startswith("/events") for p in docker.paths) == 1


def test_container_logs_are_redacted():
    bridge, _ = _bridge()
    lines = bridge.logs("api", 10)
    assert lines == ["line one token=***", "ERROR two"]
    assert bridge.logs("nope", 10) == []


@pytest.fixture
def server():
    bridge, _ = _bridge()
    servers: list[BridgeServer] = []

    def start(token: str | None) -> str:
        srv = BridgeServer(("127.0.0.1", 0), bridge, token)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        servers.append(srv)
        return f"http://127.0.0.1:{srv.server_address[1]}"

    yield start
    for srv in servers:
        srv.shutdown()
        srv.server_close()


def _get(url: str, token: str | None = None, method: str = "GET") -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, method=method)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_the_bridge_serves_health_with_its_clock_and_the_list_open(server):
    base = server(TOKEN)
    assert _get(f"{base}/health") == (200, {"status": "ok", "now": NOW})
    assert _get(f"{base}/containers")[0] == 200


def test_bridge_logs_need_its_token_and_a_valid_service(server):
    base = server(TOKEN)
    assert _get(f"{base}/logs?service=api")[0] == 401
    assert _get(f"{base}/logs?service=../etc", TOKEN)[0] == 400
    status, body = _get(f"{base}/logs?service=api&tail=5", TOKEN)
    assert status == 200
    assert SECRET not in json.dumps(body)
    assert _get(f"{server(None)}/logs?service=api", TOKEN)[0] == 503


def test_the_bridge_is_read_only(server):
    base = server(TOKEN)
    assert _get(f"{base}/containers", method="POST")[0] == 405
