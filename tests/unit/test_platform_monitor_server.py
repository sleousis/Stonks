"""stonks-monitor's routes on a real loopback server: the token guards
everything but /health, nothing changes state, and logs leave redacted."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.server import MonitorServer
from stonks.platform_monitor.settings import LogFile, MonitorSettings
from stonks.platform_monitor.sources.base import ResourceSource
from stonks.platform_monitor.sources.logs import LogsSource
from stonks.platform_monitor.store import HistoryStore

TOKEN = "monitor-token-" + "x" * 20
BRIDGE_TOKEN = "bridge-token-" + "y" * 20


class StaticHost(ResourceSource):
    key = "host"

    def every_seconds(self) -> float:
        return 15.0

    def collect(self, now: float) -> SourceReading:
        return SourceReading(
            source="host",
            measured_at=now,
            metrics={
                "host.cpu_pct": 12.0,
                "host.ram_available_gb": 8.0,
                "host.disk.c.free_pct": 40.0,
            },
        )


class Clock:
    def __init__(self, now: float = 1_796_000_000.0) -> None:
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def stack(tmp_path) -> Iterator[dict[str, Any]]:
    log = tmp_path / "app.log"
    log.write_text("", encoding="utf-8")
    settings = MonitorSettings(
        home=tmp_path / "home",
        log_files=[LogFile(name="app", path=log)],
        bridge_url="http://127.0.0.1:9",
        gpu="off",
    )
    clock = Clock()
    store = HistoryStore(settings.history_path, 7, 64)
    logs = LogsSource(settings)
    collector = Collector(settings, [StaticHost(settings), logs], store, clock=clock)
    collector.run_sync()
    bridge_calls: list[tuple[str, dict[str, str]]] = []

    def fake_get(url, timeout, headers=None):
        bridge_calls.append((url, headers or {}))
        return {"lines": ['{"level": "error", "event": "boom token=abc123"}', "plain info line"]}

    servers = []

    def start(token: str | None = TOKEN) -> str:
        server = MonitorServer(("127.0.0.1", 0), collector, token, store, fake_get, BRIDGE_TOKEN)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        servers.append(server)
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield {
        "start": start,
        "log": log,
        "collector": collector,
        "clock": clock,
        "bridge_calls": bridge_calls,
    }
    for server in servers:
        server.shutdown()
        server.server_close()
    collector.stop()
    store.close()


def _call(url: str, token: str | None = TOKEN, method: str = "GET") -> tuple[int, dict[str, Any]]:
    request = urllib.request.Request(url, method=method)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_health_is_open_and_says_nothing_else(stack):
    base = stack["start"]()
    assert _call(f"{base}/health", token=None) == (200, {"status": "ok"})


@pytest.mark.parametrize("path", ["/board", "/detail", "/history", "/logs?file=app"])
def test_every_other_route_needs_the_token(stack, path):
    base = stack["start"]()
    assert _call(base + path, token=None)[0] == 401
    assert _call(base + path, token="wrong-" + "z" * 30)[0] == 401


def test_with_no_token_configured_nothing_is_served_open(stack):
    base = stack["start"](token=None)
    assert _call(f"{base}/board", token=None)[0] == 503
    assert _call(f"{base}/board", token=TOKEN)[0] == 503


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_the_monitor_is_read_only(stack, method):
    base = stack["start"]()
    assert _call(f"{base}/board", method=method)[0] == 405


def test_the_board_has_the_four_platform_parts(stack):
    base = stack["start"]()
    status, body = _call(f"{base}/board")
    assert status == 200
    assert set(body["components"]) == {"containers", "resources", "gpu", "monitoring"}
    assert body["components"]["resources"]["state"] == "up"
    assert body["components"]["gpu"]["state"] == "off"
    assert body["components"]["containers"]["state"] == "unknown"  # no bridge reading yet
    assert body["components"]["monitoring"]["state"] == "up"


def test_the_board_shows_the_monitor_down_when_passes_stop(stack):
    base = stack["start"]()
    stack["clock"].now += 600
    assert _call(f"{base}/board")[1]["components"]["monitoring"]["state"] == "down"


def test_detail_carries_readings_and_reasons(stack):
    base = stack["start"]()
    status, body = _call(f"{base}/detail")
    assert status == 200
    assert body["readings"]["host"]["metrics"]["host.cpu_pct"] == 12.0
    assert "reasons" in body["board"]["components"]["monitoring"]


def test_history_lists_keys_and_returns_points(stack):
    base = stack["start"]()
    status, body = _call(f"{base}/history")
    assert status == 200
    assert "host.cpu_pct" in body["keys"]
    status, body = _call(f"{base}/history?key=host.cpu_pct&hours=1")
    assert body["points"][0][1] == 12.0
    assert _call(f"{base}/history?key=x&hours=soon")[0] == 400


def test_native_log_tails_are_redacted_and_filtered(stack):
    stack["log"].write_text(
        f"ERROR call failed Authorization: Bearer {TOKEN}\nINFO fine\n", encoding="utf-8"
    )
    stack["collector"].run_sync()
    base = stack["start"]()
    status, body = _call(f"{base}/logs?file=app&level=error")
    assert status == 200
    assert len(body["lines"]) == 1
    assert TOKEN not in body["lines"][0]
    assert _call(f"{base}/logs?file=app&level=debug")[0] == 400


def test_container_logs_go_through_the_bridge_with_its_token_and_are_redacted(stack):
    base = stack["start"]()
    status, body = _call(f"{base}/logs?service=api&limit=50")
    assert status == 200
    assert body["lines"][0].endswith('token=***"}')
    url, headers = stack["bridge_calls"][-1]
    assert url == "http://127.0.0.1:9/logs?service=api&tail=50"
    assert headers == {"Authorization": f"Bearer {BRIDGE_TOKEN}"}
    status, body = _call(f"{base}/logs?service=api&level=error")
    assert len(body["lines"]) == 1


def test_an_unknown_route_is_not_found(stack):
    base = stack["start"]()
    assert _call(f"{base}/containers")[0] == 404
