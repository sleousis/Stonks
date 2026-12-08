"""The monitor's tailnet fallback page (containers plan section 5): when the
app is down, tailnet admins named in an allow list read the same detail
through ``tailscale serve``. Off without a list, read only, no token in the
page, no script, and log text escaped and redacted."""

from __future__ import annotations

import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from typing import Any

import pytest

from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.page import render_page
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.server import MonitorServer
from stonks.platform_monitor.settings import LogFile, MonitorSettings
from stonks.platform_monitor.sources.base import ResourceSource
from stonks.platform_monitor.sources.logs import LogsSource
from stonks.platform_monitor.store import HistoryStore

TOKEN = "monitor-token-" + "p" * 24
ADMIN = "owner@github"


class Host(ResourceSource):
    key = "host"

    def every_seconds(self) -> float:
        return 15.0

    def collect(self, now: float) -> SourceReading:
        return SourceReading(
            source="host",
            measured_at=now,
            metrics={"host.cpu_pct": 42.0, "host.ram_used_pct": 70.0, "host.ram_available_gb": 9.0},
            detail={
                "disks": [{"key": "c", "path": "C:\\", "readable": True, "free_pct": 30.0}],
                "processes": [{"name": "<ollama>", "count": 1, "rss_mb": 300.0}],
            },
        )


def _stack(tmp_path, allow: list[str]) -> tuple[MonitorSettings, Collector, HistoryStore]:
    log = tmp_path / "app.log"
    log.write_text(
        f"ERROR <script>alert(1)</script> Authorization: Bearer {TOKEN} to bob@example.com\n",
        encoding="utf-8",
    )
    settings = MonitorSettings(
        home=tmp_path / "home",
        log_files=[LogFile(name="app", path=log)],
        gpu="off",
        fallback_logins=allow,
    )
    store = HistoryStore(settings.history_path, 7, 64)
    collector = Collector(settings, [Host(settings), LogsSource(settings)], store)
    collector.run_sync()
    return settings, collector, store


@pytest.fixture
def serve(tmp_path) -> Iterator[Any]:
    made: list[tuple[MonitorServer, Collector, HistoryStore]] = []

    def start(allow: list[str]) -> str:
        _, collector, store = _stack(tmp_path, allow)
        server = MonitorServer(("127.0.0.1", 0), collector, TOKEN, store)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        made.append((server, collector, store))
        return f"http://127.0.0.1:{server.server_address[1]}"

    yield start
    for server, collector, store in made:
        server.shutdown()
        server.server_close()
        collector.stop()
        store.close()


def _get(url: str, login: str | None) -> tuple[int, dict[str, str], str]:
    request = urllib.request.Request(url)
    if login is not None:
        request.add_header("Tailscale-User-Login", login)
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, dict(response.headers), response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read().decode("utf-8")


def test_the_page_is_off_without_an_allow_list(serve):
    base = serve([])
    assert _get(f"{base}/page", ADMIN)[0] == 404


def test_only_listed_tailnet_logins_read_the_page(serve):
    base = serve([ADMIN])
    assert _get(f"{base}/page", None)[0] == 403
    assert _get(f"{base}/page", "someone@else")[0] == 403
    status, headers, body = _get(f"{base}/page", "Owner@GitHub")
    assert status == 200
    assert headers["Content-Type"].startswith("text/html")
    assert "script-src" not in headers["Content-Security-Policy"]
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert headers["Cache-Control"] == "no-store"
    assert "Server resources" in body and "42" in body


def test_the_page_carries_no_token_no_script_and_escaped_redacted_logs(serve):
    base = serve([ADMIN])
    body = _get(f"{base}/page", ADMIN)[2]
    assert TOKEN not in body
    assert "<script" not in body.lower()
    assert "&lt;script&gt;" in body
    assert "bob@example.com" not in body
    assert "&lt;ollama&gt;" in body
    assert "C:\\" not in body


def test_render_page_alone_is_a_whole_document(tmp_path):
    _, collector, store = _stack(tmp_path, [ADMIN])
    try:
        html = render_page(collector, secrets=(TOKEN,))
    finally:
        collector.stop()
        store.close()
    assert html.startswith("<!DOCTYPE html>")
    assert 'name="viewport"' in html
    assert "</html>" in html


def test_logins_in_settings_are_normalised():
    settings = MonitorSettings(fallback_logins=[" Owner@GitHub "])
    assert settings.fallback_logins == ["owner@github"]
