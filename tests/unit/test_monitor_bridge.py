"""The monitor bridge: container list, stats and health, never inspect or env."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from stonks.ops import monitor_bridge as mb

SECRET = "sk-fake-secret-value-123"
CID = "a" * 64

LIST = [
    {
        "Id": CID,
        "Names": ["/stonks-api-1"],
        "Image": "ghcr.io/owner/stonks:sha-abc",
        "ImageID": "sha256:1234",
        "Command": f"stonks serve --token {SECRET}",
        "Created": 1765000000,
        "State": "running",
        "Status": "Up 3 hours (healthy)",
        "Labels": {
            "com.docker.compose.project": "stonks",
            "com.docker.compose.service": "api",
            "secret.label": SECRET,
        },
        "Mounts": [{"Source": "/srv/stonks/data"}],
        "NetworkSettings": {"Networks": {"stonks_default": {"IPAddress": "172.31.250.2"}}},
    },
    {
        "Id": "b" * 64,
        "Names": ["/stonks-lab-worker-1"],
        "Image": "ghcr.io/owner/stonks:sha-abc",
        "State": "exited",
        "Status": "Exited (137) 5 minutes ago",
        "Labels": {"com.docker.compose.service": "lab-worker"},
    },
]

STATS = {
    "read": "2026-12-07T10:00:00Z",
    "cpu_stats": {
        "cpu_usage": {"total_usage": 3_000_000_000},
        "system_cpu_usage": 120_000_000_000,
        "online_cpus": 4,
    },
    "precpu_stats": {
        "cpu_usage": {"total_usage": 2_000_000_000},
        "system_cpu_usage": 100_000_000_000,
    },
    "memory_stats": {
        "usage": 600 * 1024**2,
        "limit": 2 * 1024**3,
        "stats": {"inactive_file": 100 * 1024**2},
    },
    "networks": {
        "eth0": {"rx_bytes": 1000, "tx_bytes": 2000},
        "eth1": {"rx_bytes": 10, "tx_bytes": 20},
    },
    "blkio_stats": {
        "io_service_bytes_recursive": [
            {"op": "read", "value": 4096},
            {"op": "write", "value": 8192},
            {"op": "Read", "value": 4},
        ]
    },
    "pids_stats": {"current": 42},
}

EVENTS = [
    {
        "Type": "container",
        "Action": "start",
        "Actor": {
            "ID": CID,
            "Attributes": {"name": "stonks-api-1", "com.docker.compose.service": "api"},
        },
    },
    {
        "Type": "container",
        "Action": "oom",
        "Actor": {
            "ID": CID,
            "Attributes": {"name": "stonks-api-1", "com.docker.compose.service": "api"},
        },
    },
    {
        "Type": "container",
        "Action": "die",
        "Actor": {
            "ID": CID,
            "Attributes": {
                "name": "stonks-api-1",
                "exitCode": "137",
                "com.docker.compose.service": "api",
                "secret": SECRET,
            },
        },
    },
    {
        "Type": "container",
        "Action": "start",
        "Actor": {"ID": CID, "Attributes": {"name": "stonks-api-1"}},
    },
]


class _FakeDocker(BaseHTTPRequestHandler):
    paths: list[str] = []

    def log_message(self, *a):
        return None

    def do_GET(self):
        type(self).paths.append(self.path)
        if self.path.startswith("/containers/json"):
            body = json.dumps(LIST).encode()
        elif self.path.startswith(f"/containers/{CID}/stats"):
            body = json.dumps(STATS).encode()
        elif self.path.startswith("/containers/") and "/stats" in self.path:
            self.send_response(404)
            self.end_headers()
            return
        elif self.path == "/_ping":
            body = b"OK"
        elif self.path.startswith("/events"):
            body = "".join(json.dumps(e) + "\n" for e in EVENTS).encode()
        else:
            self.send_response(403)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _serve(handler) -> Iterator[ThreadingHTTPServer]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        yield server
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
def docker():
    _FakeDocker.paths = []
    yield from _serve(_FakeDocker)


@pytest.fixture
def client(docker):
    return mb.DockerClient(f"tcp://127.0.0.1:{docker.server_address[1]}", timeout=5)


def test_the_container_list_keeps_only_safe_fields(client):
    rows = mb.list_containers(client)
    api = rows[0]
    assert api == {
        "id": CID[:12],
        "name": "stonks-api-1",
        "service": "api",
        "project": "stonks",
        "image": "ghcr.io/owner/stonks:sha-abc",
        "state": "running",
        "status": "Up 3 hours (healthy)",
        "health": "healthy",
        "created": 1765000000,
    }
    assert rows[1]["health"] is None
    assert SECRET not in json.dumps(rows)


@pytest.mark.parametrize(
    ("status", "health"),
    [
        ("Up 3 hours (healthy)", "healthy"),
        ("Up 1 minute (health: starting)", "starting"),
        ("Up 2 hours (unhealthy)", "unhealthy"),
        ("Up 2 hours", None),
        ("Exited (0) 1 hour ago", None),
    ],
)
def test_health_comes_from_the_status_text(status, health):
    assert mb.health_from_status(status) == health


def test_stats_are_summarised_as_numbers(client):
    s = mb.container_stats(client, CID)
    assert s["cpu_pct"] == pytest.approx(20.0)  # 1e9 / 20e9 * 4 cpus * 100
    assert s["mem_bytes"] == 500 * 1024**2  # usage minus inactive page cache
    assert s["mem_limit_bytes"] == 2 * 1024**3
    assert s["mem_pct"] == pytest.approx(500 / 2048 * 100)
    assert s["net_rx_bytes"] == 1010
    assert s["net_tx_bytes"] == 2020
    assert s["block_read_bytes"] == 4100
    assert s["block_write_bytes"] == 8192
    assert s["pids"] == 42


def test_stats_handle_a_first_sample_with_no_previous_cpu():
    raw = {"cpu_stats": {"cpu_usage": {"total_usage": 5}}, "precpu_stats": {}, "memory_stats": {}}
    s = mb.summarise_stats(raw)
    assert s["cpu_pct"] is None
    assert s["mem_bytes"] is None


def test_only_running_containers_get_stats_and_only_by_hex_id(client, docker):
    rows = mb.stats_for_running(client)
    assert [r["name"] for r in rows] == ["stonks-api-1"]
    requested = [p for p in _FakeDocker.paths if "/stats" in p]
    assert requested == [f"/containers/{CID}/stats?stream=false"]


@pytest.mark.parametrize("bad", ["../../info", "abc/../json", "", "x" * 64, CID + "/json"])
def test_an_id_that_is_not_hex_is_refused(client, bad):
    with pytest.raises(ValueError):
        mb.container_stats(client, bad)


def test_the_bridge_never_asks_docker_for_inspect_or_env(client, docker):
    mb.list_containers(client)
    mb.stats_for_running(client)
    for path in _FakeDocker.paths:
        assert path.startswith(("/containers/json", "/_ping", "/events")) or path.endswith(
            "/stats?stream=false"
        ), path


def test_events_count_ooms_exits_and_starts_per_container():
    counter = mb.EventCounter(clock=lambda: 1000.0)
    for e in EVENTS:
        counter.feed(e)
    counts = counter.snapshot()
    api = counts["stonks-api-1"]
    assert api["starts"] == 2
    assert api["oom_kills"] == 1
    assert api["exits"] == 1
    assert api["last_exit_code"] == 137
    assert api["last_event_at"] == 1000.0
    assert SECRET not in json.dumps(counts)


def test_events_of_other_types_are_ignored():
    counter = mb.EventCounter()
    counter.feed({"Type": "network", "Action": "connect", "Actor": {"Attributes": {"name": "x"}}})
    counter.feed(
        {"Type": "container", "Action": "exec_start", "Actor": {"Attributes": {"name": "x"}}}
    )
    assert counter.snapshot() == {}


def test_the_event_stream_is_read_line_by_line(client):
    counter = mb.EventCounter()
    stop = threading.Event()
    mb.read_events_once(client, counter, stop)
    assert counter.snapshot()["stonks-api-1"]["oom_kills"] == 1


def _get(url: str, token: str | None = None) -> tuple[int, dict]:
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


@pytest.fixture
def bridge(client):
    counter = mb.EventCounter()
    server = mb.make_server("127.0.0.1", 0, client=client, counter=counter, token=None)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_the_bridge_serves_health_containers_and_stats(bridge):
    code, health = _get(f"{bridge}/health")
    assert code == 200
    assert health["ok"] is True
    assert health["docker"] is True
    code, body = _get(f"{bridge}/containers")
    assert code == 200
    assert [c["service"] for c in body["containers"]] == ["api", "lab-worker"]
    assert "events" in body
    code, body = _get(f"{bridge}/stats")
    assert code == 200
    assert body["stats"][0]["cpu_pct"] == pytest.approx(20.0)


def test_the_bridge_answers_404_for_any_other_path(bridge):
    for path in ("/containers/json", f"/containers/{CID}/json", "/info", "/version"):
        code, _ = _get(f"{bridge}{path}")
        assert code == 404, path


def test_health_reports_docker_down_without_failing(unused_tcp_port):
    client = mb.DockerClient(f"tcp://127.0.0.1:{unused_tcp_port}", timeout=1)
    server = mb.make_server("127.0.0.1", 0, client=client, counter=mb.EventCounter(), token=None)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        code, health = _get(f"{url}/health")
        assert code == 200
        assert health == {"ok": True, "docker": False}
        code, body = _get(f"{url}/containers")
        assert code == 502
        assert body == {"error": "docker unreachable"}
    finally:
        server.shutdown()
        server.server_close()


def test_a_token_is_required_when_set(client):
    server = mb.make_server("127.0.0.1", 0, client=client, counter=mb.EventCounter(), token="tok")
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        assert _get(f"{url}/containers")[0] == 401
        assert _get(f"{url}/containers", token="wrong")[0] == 401
        assert _get(f"{url}/containers", token="tok")[0] == 200
        # /health stays open for the Docker healthcheck.
        assert _get(f"{url}/health")[0] == 200
    finally:
        server.shutdown()
        server.server_close()


def test_the_token_is_read_from_a_file(tmp_path):
    f = tmp_path / "token"
    f.write_text("abc\n")
    assert mb.read_token({"MONITOR_BRIDGE_TOKEN_FILE": str(f)}) == "abc"
    assert mb.read_token({}) is None


@pytest.fixture
def unused_tcp_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
