"""The console's Platform view (containers plan section 5): the app reads the
native monitor's token routes and shapes them for admins. It never fails a
request when the monitor is away, and no secret leaves it."""

from __future__ import annotations

from typing import Any

import pytest

from stonks.platform_view.service import PlatformService
from stonks.platform_view.settings import PlatformSettings
from stonks.platform_view.source import MonitorRefused, MonitorUnreachable, PlatformSource

TOKEN = "monitor-token-" + "y" * 24
NOW = 1_796_000_000.0


def _detail() -> dict[str, Any]:
    return {
        "board": {
            "checked_at": "2026-12-08T10:00:00+00:00",
            "overall": "degraded",
            "updating": False,
            "components": {
                "containers": {
                    "name": "Containers",
                    "state": "degraded",
                    "message": "A service is starting, busy or being updated.",
                    "age_seconds": 4.0,
                    "reasons": ["api starting"],
                },
                "resources": {
                    "name": "Server resources",
                    "state": "up",
                    "message": "Processor, memory, disks and clock are fine.",
                    "age_seconds": 2.0,
                    "reasons": [],
                },
            },
        },
        "readings": {
            "host": {
                "source": "host",
                "measured_at": NOW - 2,
                "ok": True,
                "available": True,
                "metrics": {
                    "host.cpu_pct": 23.5,
                    "host.ram_total_gb": 32.0,
                    "host.ram_available_gb": 9.5,
                    "host.ram_used_pct": 70.3,
                    "host.vm_running": 1.0,
                    "host.vm_rss_gb": 11.2,
                },
                "detail": {
                    "disks": [
                        {
                            "key": "c",
                            "path": "C:\\",
                            "readable": True,
                            "total_gb": 930.0,
                            "free_gb": 200.0,
                            "free_pct": 21.5,
                        }
                    ],
                    "vm": {"found": True, "readable": True, "expected": True},
                    "processes": [{"name": "ollama", "count": 1, "rss_mb": 512.0}],
                },
                "error": None,
            },
            "gpu": {
                "source": "gpu",
                "measured_at": NOW - 3,
                "ok": True,
                "available": True,
                "metrics": {},
                "detail": {
                    "cards": [
                        {
                            "util_pct": 40.0,
                            "vram_used_mb": 6000.0,
                            "vram_total_mb": 10240.0,
                            "temp_c": 61.0,
                            "power_w": 120.0,
                        }
                    ]
                },
                "error": None,
            },
            "clock": {
                "source": "clock",
                "measured_at": NOW - 5,
                "ok": True,
                "available": True,
                "metrics": {"clock.skew_seconds": -0.42},
                "detail": {},
                "error": None,
            },
            "containers": {
                "source": "containers",
                "measured_at": NOW - 4,
                "ok": True,
                "available": True,
                "metrics": {},
                "detail": {
                    "services": [
                        {
                            "name": "stonks-api-1",
                            "service": "api",
                            "state": "running",
                            "health": "starting",
                            "image": "ghcr.io/x/stonks@sha256:" + "a" * 64,
                            "cpu_pct": 55.0,
                            "mem_bytes": 2 * 1024**3,
                            "mem_limit_bytes": 14 * 1024**3,
                            "mem_pct": 14.3,
                            "net_rx_per_s": 1000.0,
                            "blk_write_per_s": 2048.0,
                            "last_exit_code": 75,
                            "crashes_recent": 0,
                            "ooms_recent": 0,
                            "restarts_24h": 1,
                        }
                    ]
                },
                "error": None,
            },
            "logs": {
                "source": "logs",
                "measured_at": NOW - 1,
                "ok": True,
                "available": True,
                "metrics": {},
                "detail": {
                    "files": [{"name": "app", "readable": True, "errors": 3, "warnings": 1}]
                },
                "error": None,
            },
        },
        "sources": ["host", "gpu", "clock", "containers", "logs"],
    }


class FakeSource(PlatformSource):
    def __init__(self, detail: dict[str, Any] | Exception | None = None) -> None:
        self.detail_value = _detail() if detail is None else detail
        self.history_calls: list[tuple[str, float]] = []
        self.log_calls: list[tuple[str, str | None, int]] = []
        self.series: dict[str, list[list[float]]] = {
            "host.cpu_pct": [[NOW - 3600 + i * 10, float(i % 50)] for i in range(360)],
        }
        self.lines = [
            f"2026-12-08 ERROR sent to bob@example.com with token={TOKEN}",
            "plain line",
        ]

    def detail(self) -> dict[str, Any]:
        if isinstance(self.detail_value, Exception):
            raise self.detail_value
        return self.detail_value

    def history(self, key: str, hours: float) -> list[list[float]]:
        self.history_calls.append((key, hours))
        return self.series.get(key, [])

    def logs(self, file: str, level: str | None, limit: int) -> list[str]:
        self.log_calls.append((file, level, limit))
        return self.lines[-limit:]


def _service(source: PlatformSource | None, **kw: Any) -> PlatformService:
    settings = PlatformSettings(**kw)
    return PlatformService(
        settings=lambda: settings, source=source, clock=lambda: NOW, secrets=(TOKEN,)
    )


def test_not_set_up_says_so_without_calling_anything():
    view = _service(None).overview()
    assert view.reachable is False
    assert view.setup == "not_set_up"
    assert "STONKS_MONITOR_TOKEN" in (view.reason or "")
    assert view.parts == [] and view.services == []


@pytest.mark.parametrize(
    ("error", "setup"),
    [(MonitorUnreachable("refused"), "unreachable"), (MonitorRefused("401"), "refused")],
)
def test_a_missing_or_refusing_monitor_is_an_answer_not_an_error(error, setup):
    view = _service(FakeSource(error)).overview()
    assert view.reachable is False
    assert view.setup == setup
    assert view.reason


def test_overview_shapes_host_gpu_clock_services_and_logs():
    view = _service(FakeSource()).overview()
    assert view.reachable is True and view.setup == "ok"
    assert view.overall == "degraded"
    parts = {p.key: p for p in view.parts}
    assert parts["containers"].reasons == ["api starting"]
    host = view.host
    assert host is not None
    assert host.cpu_pct == pytest.approx(23.5)
    assert host.ram_used_pct == pytest.approx(70.3)
    assert host.vm_running is True and host.vm_rss_gb == pytest.approx(11.2)
    assert [d.key for d in host.disks] == ["c"]
    assert host.processes[0].name == "ollama"
    assert view.gpus[0].vram_total_mb == pytest.approx(10240.0)
    assert view.clock_skew_seconds == pytest.approx(-0.42)
    api = view.services[0]
    assert api.service == "api" and api.health == "starting"
    assert api.mem_mb == pytest.approx(2048.0)
    assert api.mem_limit_mb == pytest.approx(14 * 1024.0)
    assert api.image_digest == "sha256:" + "a" * 12
    assert api.restarts_24h == 1
    assert view.log_files[0].errors == 3


def test_overview_never_carries_host_paths():
    dumped = _service(FakeSource()).overview().model_dump_json()
    assert "C:\\\\" not in dumped and "C:\\" not in dumped


def test_overview_is_cached_briefly():
    source = FakeSource()
    service = _service(source, cache_seconds=10)
    service.overview()
    source.detail_value = MonitorUnreachable("gone")
    assert service.overview().reachable is True


def test_history_is_downsampled_and_capped():
    source = FakeSource()
    view = _service(source).history("host.cpu_pct", hours=1)
    assert view.key == "host.cpu_pct"
    assert 0 < len(view.points) <= 120
    assert source.history_calls == [("host.cpu_pct", 1.0)]
    # times stay in order, values stay inside the raw range
    times = [p[0] for p in view.points]
    assert times == sorted(times)


def test_history_hours_are_bounded():
    source = FakeSource()
    _service(source).history("host.cpu_pct", hours=10_000)
    assert source.history_calls[-1][1] == 24 * 7


@pytest.mark.parametrize("key", ["", "../x", "host cpu", "a" * 200, "host.cpu_pct?x=1"])
def test_history_refuses_odd_keys(key):
    with pytest.raises(ValueError):
        _service(FakeSource()).history(key, hours=1)


def test_logs_are_redacted_again_in_the_app():
    view = _service(FakeSource()).logs("app", level="error", limit=50)
    text = "\n".join(view.lines)
    assert TOKEN not in text
    assert "bob@example.com" not in text
    assert view.file == "app"


@pytest.mark.parametrize("name", ["", "../app", "APP", "a b"])
def test_logs_refuse_odd_file_names(name):
    with pytest.raises(ValueError):
        _service(FakeSource()).logs(name, level=None, limit=10)


def test_logs_limit_is_capped():
    source = FakeSource()
    _service(source).logs("app", level=None, limit=10_000)
    assert source.log_calls[-1][2] == 500


def test_history_and_logs_when_monitor_is_away_raise_a_typed_error():
    service = _service(None)
    with pytest.raises(MonitorUnreachable):
        service.history("host.cpu_pct", hours=1)


def test_overview_carries_short_sparklines_for_host_and_services():
    source = FakeSource()
    source.series["containers.stonks-api-1.mem_pct"] = [[NOW - 60, 10.0], [NOW, 12.0]]
    view = _service(source).overview()
    assert 0 < len(view.sparks["host.cpu_pct"]) <= 60
    assert view.sparks["containers.stonks-api-1.mem_pct"] == [10.0, 12.0]
    asked = {key for key, _ in source.history_calls}
    assert {"host.cpu_pct", "host.ram_used_pct", "containers.stonks-api-1.cpu_pct"} <= asked


def test_a_failing_sparkline_read_leaves_the_overview_whole():
    class Flaky(FakeSource):
        def history(self, key: str, hours: float) -> list[list[float]]:
            raise MonitorUnreachable("slow")

    view = _service(Flaky()).overview()
    assert view.reachable is True
    assert view.sparks == {}
