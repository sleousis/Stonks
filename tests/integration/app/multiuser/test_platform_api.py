"""The console's Platform tab over the API (containers plan section 5):
admins in a signed-in browser only, read only, always 200 for the overview
even with no monitor, and a real monitor's detail shaped end to end."""

from __future__ import annotations

import threading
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
from stonks.platform_view.service import PlatformService
from stonks.platform_view.settings import PlatformSettings
from stonks.platform_view.source import HttpPlatformSource
from tests.integration.app.stepup import allow_step_up

URL = "/api/platform"
TOKEN = "monitor-token-" + "z" * 24


class Host(ResourceSource):
    key = "host"

    def every_seconds(self) -> float:
        return 15.0

    def collect(self, now: float) -> SourceReading:
        return SourceReading(
            source="host",
            measured_at=now,
            metrics={"host.cpu_pct": 31.0, "host.ram_used_pct": 64.0},
            detail={"disks": [{"key": "c", "path": "C:\\", "readable": True, "free_pct": 30.0}]},
        )


@pytest.fixture
def monitor(tmp_path) -> Iterator[str]:
    log = tmp_path / "app.log"
    log.write_text(f"ERROR mail to eve@example.com token={TOKEN}\n", encoding="utf-8")
    settings = MonitorSettings(
        home=tmp_path / "home", log_files=[LogFile(name="app", path=log)], gpu="off"
    )
    store = HistoryStore(settings.history_path, 7, 64)
    collector = Collector(settings, [Host(settings), LogsSource(settings)], store)
    collector.run_sync()
    server = MonitorServer(("127.0.0.1", 0), collector, TOKEN, store)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    collector.stop()
    store.close()


def _use(app: Any, url: str, token: str = TOKEN) -> None:
    settings = PlatformSettings(monitor_url=url, cache_seconds=0)
    app.state.services.platform = PlatformService(
        settings=lambda: settings,
        source=HttpPlatformSource(url, token, 2.0),
        secrets=(token,),
    )


def test_only_admins_with_a_browser_session_read_the_platform(app, client, people):
    # API tokens never reach it, not even an admin's.
    for name in ("alice", "vic", "ada"):
        assert client.get(URL, headers=people[name]["headers"]).status_code == 403
    allow_step_up(app)
    for name in ("alice", "vic"):
        assert client.get(URL, headers=people[name]["headers"]).status_code == 403
    assert client.get(URL, headers=people["ada"]["headers"]).status_code == 200


def test_no_monitor_is_an_answer_not_an_error(app, client, people):
    allow_step_up(app)
    got = client.get(URL, headers=people["ada"]["headers"])
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["reachable"] is False
    assert body["setup"] in ("not_set_up", "unreachable")
    logs = client.get(f"{URL}/logs?file=app", headers=people["ada"]["headers"])
    assert logs.status_code == 503
    assert logs.json()["code"] == "monitor_unavailable"


def test_a_real_monitor_end_to_end(app, client, people, monitor):
    allow_step_up(app)
    _use(app, monitor)
    headers = people["ada"]["headers"]
    body = client.get(URL, headers=headers).json()
    assert body["reachable"] is True and body["setup"] == "ok"
    assert body["host"]["cpu_pct"] == 31.0
    assert "C:\\" not in str(body)
    assert any(p["key"] == "resources" for p in body["parts"])
    logs = client.get(f"{URL}/logs?file=app&level=error", headers=headers).json()
    text = "\n".join(logs["lines"])
    assert "ERROR" in text and TOKEN not in text and "eve@example.com" not in text
    hist = client.get(f"{URL}/history?key=host.cpu_pct&hours=1", headers=headers)
    assert hist.status_code == 200 and hist.json()["key"] == "host.cpu_pct"


def test_a_wrong_token_says_refused(app, client, people, monitor):
    allow_step_up(app)
    _use(app, monitor, token="wrong-token-" + "q" * 24)
    body = client.get(URL, headers=people["ada"]["headers"]).json()
    assert body["reachable"] is False and body["setup"] == "refused"


def test_odd_inputs_are_refused(app, client, people, monitor):
    allow_step_up(app)
    _use(app, monitor)
    headers = people["ada"]["headers"]
    assert client.get(f"{URL}/logs?file=../x", headers=headers).status_code == 422
    assert client.get(f"{URL}/history?key=a%20b", headers=headers).status_code == 422
    assert client.post(URL, headers=headers).status_code == 405
