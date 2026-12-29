"""stonks-monitor sources with fake psutil, NVML, bridge and files."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from stonks.platform_monitor.settings import LogFile, MonitorSettings
from stonks.platform_monitor.sources import ResourceSource, discover_sources
from stonks.platform_monitor.sources.clock import ClockSource
from stonks.platform_monitor.sources.containers import ContainersSource
from stonks.platform_monitor.sources.deploy import DeploySource
from stonks.platform_monitor.sources.gpu import GpuSource, NvmlReader, parse_nvidia_smi
from stonks.platform_monitor.sources.host import HostSource
from stonks.platform_monitor.sources.logs import LogsSource, line_level

GB = 1024**3


def _settings(tmp_path, **kw):
    return MonitorSettings(home=tmp_path / "home", **kw)


def test_sources_are_discovered_from_the_package():
    found = discover_sources()
    assert set(found) == {"clock", "containers", "deploy", "gpu", "host", "logs"}
    assert all(issubclass(cls, ResourceSource) for cls in found.values())


# ---- host -----------------------------------------------------------------------------


class FakePs:
    def __init__(self, procs, disks=None):
        self.procs = procs
        self.disks = disks or {}
        self.intervals: list[float | None] = []

    def cpu_percent(self, interval=None):
        self.intervals.append(interval)
        return 42.0

    def virtual_memory(self):
        return SimpleNamespace(total=32 * GB, available=3 * GB, percent=90.6)

    def swap_memory(self):
        return SimpleNamespace(used=2 * GB)

    def disk_usage(self, path):
        if path not in self.disks:
            raise OSError("no such disk")
        total, free = self.disks[path]
        return SimpleNamespace(total=total, free=free)

    def process_iter(self, attrs):
        return [SimpleNamespace(info=p) for p in self.procs]

    def Process(self):
        return SimpleNamespace(memory_info=lambda: SimpleNamespace(rss=70 * 1024**2))


def test_host_reads_cpu_ram_disks_vm_and_named_programs(tmp_path):
    rss = SimpleNamespace(rss=6 * GB)
    ps = FakePs(
        [
            {"name": "VmmemWSL", "memory_info": rss},
            {"name": "gatus.exe", "memory_info": SimpleNamespace(rss=30 * 1024**2)},
            {"name": "ollama.exe", "memory_info": None},  # access denied
            {"name": "explorer.exe", "memory_info": rss},
        ],
        disks={"C:\\": (1000 * GB, 200 * GB), "/srv": (100 * GB, 5 * GB)},
    )
    settings = _settings(
        tmp_path, disks=["C:\\", "/srv", "Z:\\"], watch_processes=["gatus", "ollama", "caddy"]
    )
    reading = HostSource(settings, ps=ps).collect(1000.0)
    m = reading.metrics
    assert m["host.cpu_pct"] == 42.0
    assert ps.intervals == [0.5]  # the first reading waits for a CPU baseline
    assert m["host.ram_available_gb"] == pytest.approx(3.0)
    assert m["host.disk.c.free_pct"] == pytest.approx(20.0)
    assert m["host.disk.srv.free_pct"] == pytest.approx(5.0)
    assert m["host.vm_running"] == 1.0
    assert m["host.vm_rss_gb"] == pytest.approx(6.0)
    assert m["host.monitor_rss_mb"] == pytest.approx(70.0)
    disks = {d["key"]: d for d in reading.detail["disks"]}
    assert disks["z"]["readable"] is False
    procs = {p["name"]: p for p in reading.detail["processes"]}
    assert procs["gatus"] == {"name": "gatus", "count": 1, "rss_mb": 30.0}
    assert procs["ollama"]["count"] == 1  # found, memory not readable without admin
    assert procs["caddy"]["count"] == 0


def test_host_with_no_vm_reports_it_missing(tmp_path):
    reading = HostSource(
        _settings(tmp_path, disks=[]), ps=FakePs([], {"C:\\": (1, 1), "/": (1, 1)})
    ).collect(1.0)
    assert reading.metrics["host.vm_running"] == 0.0
    assert reading.detail["vm"]["found"] is False


def test_an_unreadable_vm_process_is_found_but_unread(tmp_path):
    ps = FakePs([{"name": "vmmem", "memory_info": None}], {"C:\\": (1, 1), "/": (1, 1)})
    reading = HostSource(_settings(tmp_path), ps=ps).collect(1.0)
    assert reading.metrics["host.vm_running"] == 1.0
    assert "host.vm_rss_gb" not in reading.metrics
    assert reading.detail["vm"]["readable"] is False


# ---- GPU ------------------------------------------------------------------------------


def test_nvidia_smi_output_is_parsed_and_na_fields_are_none():
    cards = parse_nvidia_smi(
        "12, 1500, 10240, 48, 23.4\n3, 100, 8192, [N/A], [Not Supported]\nbad\n"
    )
    assert cards[0] == {
        "util_pct": 12.0,
        "vram_used_mb": 1500.0,
        "vram_total_mb": 10240.0,
        "temp_c": 48.0,
        "power_w": 23.4,
    }
    assert cards[1]["temp_c"] is None
    assert cards[1]["power_w"] is None
    assert len(cards) == 2


def test_gpu_reports_the_fullest_and_hottest_card(tmp_path):
    def reader():
        return [
            {
                "util_pct": 5.0,
                "vram_used_mb": 9728.0,
                "vram_total_mb": 10240.0,
                "temp_c": 70.0,
                "power_w": 100.0,
            },
            {
                "util_pct": 1.0,
                "vram_used_mb": 100.0,
                "vram_total_mb": 1000.0,
                "temp_c": 80.0,
                "power_w": None,
            },
        ]

    reading = GpuSource(_settings(tmp_path), reader=reader).collect(1.0)
    assert reading.metrics["gpu.vram_used_pct"] == pytest.approx(95.0)
    assert reading.metrics["gpu.temp_c"] == 80.0
    assert "gpu.1.power_w" not in reading.metrics


def test_a_failing_gpu_read_is_a_reading_not_a_crash(tmp_path):
    def reader():
        raise OSError("driver gone")

    reading = GpuSource(_settings(tmp_path), reader=reader).collect(1.0)
    assert reading.ok is False
    assert reading.error == "OSError"


@pytest.mark.parametrize(("mode", "ok"), [("auto", True), ("on", False)])
def test_no_gpu_tools_is_off_in_auto_and_a_failure_when_required(tmp_path, mode, ok):
    source = GpuSource(_settings(tmp_path, gpu=mode), reader=list)
    source.reader = None  # what the constructor leaves when no tool is found
    reading = source.collect(1.0)
    assert reading.available is False
    assert reading.ok is ok


def test_gpu_off_disables_the_source(tmp_path):
    assert GpuSource.enabled(_settings(tmp_path, gpu="off")) is False


def test_the_nvml_reader_reads_every_card():
    class NVMLError(Exception):
        pass

    calls = []
    nvml = SimpleNamespace(
        NVMLError=NVMLError,
        NVML_TEMPERATURE_GPU=0,
        nvmlInit=lambda: calls.append("init"),
        nvmlShutdown=lambda: calls.append("shutdown"),
        nvmlDeviceGetCount=lambda: 1,
        nvmlDeviceGetHandleByIndex=lambda i: f"h{i}",
        nvmlDeviceGetUtilizationRates=lambda h: SimpleNamespace(gpu=30),
        nvmlDeviceGetMemoryInfo=lambda h: SimpleNamespace(used=2 * 1024**3, total=10 * 1024**3),
        nvmlDeviceGetTemperature=lambda h, s: 55,
        nvmlDeviceGetPowerUsage=lambda h: (_ for _ in ()).throw(NVMLError("not supported")),
    )
    reader = NvmlReader(nvml)
    cards = reader()
    assert cards == [
        {
            "util_pct": 30.0,
            "vram_used_mb": 2048.0,
            "vram_total_mb": 10240.0,
            "temp_c": 55.0,
            "power_w": None,
        }
    ]
    reader.close()
    assert calls == ["init", "shutdown"]


# ---- containers -------------------------------------------------------------------------

BRIDGE = "http://127.0.0.1:8097"


class FakeBridge:
    """Answers like ``stonks.ops.monitor_bridge``: /containers and /stats."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, str]]] = []
        self.events = {"starts": 1, "exits": 0, "oom_kills": 0, "last_exit_code": None}
        self.io = {"net_rx_bytes": 1000, "block_write_bytes": 0}
        self.containers = [
            {"id": "a" * 12, "name": "stonks-api-1", "service": "api", "project": "stonks",
             "image": "ghcr.io/x/stonks:sha-1", "state": "running", "status": "Up (healthy)",
             "health": "healthy", "created": 1},
            {"id": "b" * 12, "name": "rehearsal-api-1", "service": "api",
             "project": "stonks-rehearsal", "state": "running", "health": "healthy"},
        ]  # fmt: skip

    def __call__(self, url, timeout, headers=None):
        self.calls.append((url, headers or {}))
        if url.endswith("/containers"):
            return {
                "containers": self.containers,
                "events": {"stonks-api-1": dict(self.events)},
                "events_since": 0,
            }
        if url.endswith("/stats"):
            return {
                "stats": [
                    {"name": "stonks-api-1", "service": "api", "cpu_pct": 12.5,
                     "mem_bytes": 9 * GB, "mem_limit_bytes": 10 * GB, "mem_pct": 90.0,
                     "net_tx_bytes": 0, "block_read_bytes": 0, "pids": 40, **self.io},
                ]
            }  # fmt: skip
        raise AssertionError(url)


def _containers(tmp_path, bridge, **kw):
    settings = _settings(tmp_path, bridge_url=BRIDGE, **kw)
    return ContainersSource(settings, get=bridge, token="bridge-token-" + "z" * 20)


def test_containers_come_from_the_bridge_with_its_token_and_rates_between_reads(tmp_path):
    bridge = FakeBridge()
    source = _containers(tmp_path, bridge)
    first = source.collect(100.0)
    assert [u for u, _ in bridge.calls] == [f"{BRIDGE}/containers", f"{BRIDGE}/stats"]
    assert all(h == {"Authorization": "Bearer bridge-token-" + "z" * 20} for _, h in bridge.calls)
    assert first.metrics["containers.stonks-api-1.running"] == 1.0
    assert first.metrics["containers.stonks-api-1.mem_pct"] == pytest.approx(90.0)
    assert "containers.stonks-api-1.net_rx_per_s" not in first.metrics
    bridge.io = {"net_rx_bytes": 4000, "block_write_bytes": 300}
    second = source.collect(130.0)
    assert second.metrics["containers.stonks-api-1.net_rx_per_s"] == pytest.approx(100.0)
    assert second.metrics["containers.stonks-api-1.blk_write_per_s"] == pytest.approx(10.0)


def test_only_the_compose_project_counts(tmp_path):
    reading = _containers(tmp_path, FakeBridge()).collect(1.0)
    assert [r["name"] for r in reading.detail["services"]] == ["stonks-api-1"]


def test_counter_increases_become_dated_crashes_and_drained_exits_do_not_count(tmp_path):
    bridge = FakeBridge()
    source = _containers(tmp_path, bridge)
    source.collect(0.0)  # baseline counters
    bridge.events = {"starts": 2, "exits": 1, "oom_kills": 0, "last_exit_code": 75}
    row = source.collect(60.0).detail["services"][0]
    assert row["crashes_recent"] == 0
    assert row["restarts_24h"] == 1
    bridge.events = {"starts": 4, "exits": 3, "oom_kills": 1, "last_exit_code": 137}
    row = source.collect(120.0).detail["services"][0]
    assert row["crashes_recent"] == 2
    assert row["ooms_recent"] == 1
    # outside the 10 minute window the crashes no longer count
    row = source.collect(1000.0).detail["services"][0]
    assert row["crashes_recent"] == 0
    assert row["restarts_24h"] == 3


def test_a_bridge_restart_resets_the_baseline_without_inventing_events(tmp_path):
    bridge = FakeBridge()
    bridge.events = {"starts": 9, "exits": 8, "oom_kills": 2, "last_exit_code": 1}
    source = _containers(tmp_path, bridge)
    source.collect(0.0)
    bridge.events = {"starts": 1, "exits": 0, "oom_kills": 0, "last_exit_code": None}
    row = source.collect(30.0).detail["services"][0]
    assert (row["crashes_recent"], row["ooms_recent"], row["restarts_24h"]) == (0, 0, 0)


def test_an_unreachable_bridge_is_a_failed_reading(tmp_path):
    def get(url, timeout, headers=None):
        raise OSError("refused")

    settings = _settings(tmp_path, bridge_url=BRIDGE)
    reading = ContainersSource(settings, get=get, token="").collect(1.0)
    assert reading.ok is False


def test_no_bridge_token_sends_no_header(tmp_path):
    bridge = FakeBridge()
    ContainersSource(_settings(tmp_path, bridge_url=BRIDGE), get=bridge, token="").collect(1.0)
    assert all(h == {} for _, h in bridge.calls)


def test_containers_and_clock_are_off_without_a_bridge(tmp_path):
    settings = _settings(tmp_path)
    assert ContainersSource.enabled(settings) is False
    assert ClockSource.enabled(settings) is False


# ---- clock ------------------------------------------------------------------------------


def test_clock_skew_is_the_vm_date_minus_the_middle_of_the_request(tmp_path):
    ticks = iter([1000.0, 1000.2])
    settings = _settings(tmp_path, bridge_url=BRIDGE)
    source = ClockSource(
        settings, get=lambda u, t: ({"ok": True}, 1003.0), clock=lambda: next(ticks)
    )
    reading = source.collect(1000.0)
    # the Date header is whole seconds: half a second is added for its rounding
    assert reading.metrics["clock.skew_seconds"] == pytest.approx(3.4)
    assert reading.metrics["clock.round_trip_seconds"] == pytest.approx(0.2)


def test_a_clock_answer_without_a_date_is_a_failed_reading(tmp_path):
    settings = _settings(tmp_path, bridge_url=BRIDGE)
    reading = ClockSource(settings, get=lambda u, t: ({"ok": True}, None)).collect(1.0)
    assert reading.ok is False


def test_the_date_header_is_read_from_a_real_answer(tmp_path):
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from stonks.platform_monitor.fetch import get_json_with_date

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"ok": true}'
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        body, stamp = get_json_with_date(f"http://127.0.0.1:{server.server_address[1]}/health", 5)
    finally:
        server.shutdown()
        server.server_close()
    assert body == {"ok": True}
    assert stamp is not None
    assert abs(stamp - datetime.now(UTC).timestamp()) < 5


# ---- deploy -----------------------------------------------------------------------------


def _deploy(tmp_path, phase, age_seconds):
    path = tmp_path / "state.json"
    updated = datetime(2026, 12, 7, 12, tzinfo=UTC)
    path.write_text(
        json.dumps({"phase": phase, "updated_at": updated.isoformat()}), encoding="utf-8"
    )
    now = (updated + timedelta(seconds=age_seconds)).timestamp()
    return DeploySource(_settings(tmp_path, deploy_state_path=path)).collect(now)


@pytest.mark.parametrize("phase", ["draining", "backing_up", "swapping", "gate", "rolling_back"])
def test_a_fresh_deploy_phase_counts_as_updating(tmp_path, phase):
    assert _deploy(tmp_path, phase, 60).detail["updating"] is True


@pytest.mark.parametrize(
    ("phase", "age"), [("idle", 60), ("waiting_checks", 60), ("swapping", 3600)]
)
def test_idle_or_stale_deploy_state_is_not_updating(tmp_path, phase, age):
    assert _deploy(tmp_path, phase, age).detail["updating"] is False


@pytest.mark.parametrize(
    ("phase", "age", "silent"),
    [
        ("idle", 60, False),
        ("idle", 1000, True),
        ("deferred", 1000, True),
        ("building", 9000, False),  # one long step writes nothing for a while
        ("building", 3 * 86400, True),
        ("rolling_back", 6 * 3600, False),
        ("rolling_back", 8 * 3600, True),
        ("made_up", 1000, True),
    ],
)
def test_a_deployer_that_stopped_reporting_is_silent(tmp_path, phase, age, silent):
    assert _deploy(tmp_path, phase, age).detail["silent"] is silent


def test_no_deploy_state_file_is_unavailable_not_failed(tmp_path):
    reading = DeploySource(_settings(tmp_path, deploy_state_path=tmp_path / "none.json")).collect(
        1.0
    )
    assert reading.ok is True
    assert reading.available is False


# ---- logs -------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("line", "level"),
    [
        ('{"event": "x", "level": "error"}', "error"),
        ('{"event": "x", "level": "warning"}', "warning"),
        ('{"event": "x", "level": "info"}', None),
        ("2026-12-07 ERROR something broke", "error"),
        ("WARN: low disk", "warning"),
        ("all fine", None),
    ],
)
def test_line_level(line, level):
    assert line_level(line) == level


def _logs(tmp_path, path, **kw):
    settings = _settings(tmp_path, log_files=[LogFile(name="app", path=path)], **kw)
    return LogsSource(settings)


def test_a_big_log_is_read_from_its_end_only(tmp_path):
    path = tmp_path / "app.log"
    path.write_text(
        "ERROR old\n" * 50_000 + '{"level": "error", "event": "new"}\n', encoding="utf-8"
    )
    source = _logs(tmp_path, path, log_initial_read_kb=1)
    reading = source.collect(1000.0)
    # 1 KB holds about 100 short lines, never the 50,000 old ones.
    assert reading.metrics["logs.app.errors"] < 120
    assert source.tail("app")[-1].endswith('"event": "new"}')


def test_new_lines_are_read_incrementally_and_an_unfinished_line_waits(tmp_path):
    path = tmp_path / "app.log"
    path.write_text("", encoding="utf-8")
    source = _logs(tmp_path, path)
    source.collect(1.0)
    with path.open("a", encoding="utf-8") as handle:
        handle.write("ERROR one\nWARNING two\npartial ERR")
    reading = source.collect(2.0)
    assert reading.metrics["logs.app.errors"] == 1
    assert reading.metrics["logs.app.warnings"] == 1
    with path.open("a", encoding="utf-8") as handle:
        handle.write("OR three\n")
    reading = source.collect(3.0)
    assert reading.metrics["logs.app.errors"] == 2
    assert source.tail("app") == ["ERROR one", "WARNING two", "partial ERROR three"]
    assert source.tail("app", level="warning") == ["WARNING two"]


def test_counts_age_out_of_the_window(tmp_path):
    path = tmp_path / "app.log"
    path.write_text("", encoding="utf-8")
    source = _logs(tmp_path, path, log_window_seconds=300)
    source.collect(0.0)
    path.write_text("ERROR a\n", encoding="utf-8")
    assert source.collect(10.0).metrics["logs.app.errors"] == 1
    assert source.collect(400.0).metrics["logs.app.errors"] == 0


def test_a_rotated_log_is_read_from_its_start(tmp_path):
    path = tmp_path / "app.log"
    path.write_text("x" * 5000 + "\n", encoding="utf-8")
    source = _logs(tmp_path, path)
    source.collect(1.0)
    path.write_text("ERROR after rotation\n", encoding="utf-8")
    source.collect(2.0)
    assert source.tail("app")[-1] == "ERROR after rotation"


def test_tails_are_redacted_before_they_are_kept(tmp_path):
    path = tmp_path / "app.log"
    path.write_text("", encoding="utf-8")
    source = _logs(tmp_path, path)
    source.collect(1.0)
    path.write_text(
        "GET /api?api_token=SECRETVALUE1 Authorization: Bearer abcdefghijklmnop "
        "owner@example.com stk_live1234567890 123456789:AAHdqTcvCH1vGWJxfSeofSAs0K5PALDsaw\n",
        encoding="utf-8",
    )
    source.collect(2.0)
    line = source.tail("app")[-1]
    for secret in (
        "SECRETVALUE1",
        "abcdefghijklmnop",
        "owner@example.com",
        "live1234567890",
        "AAHdqTcv",
    ):
        assert secret not in line


def test_a_missing_log_file_is_unreadable_not_a_crash(tmp_path):
    reading = _logs(tmp_path, tmp_path / "missing.log").collect(1.0)
    assert reading.detail["files"][0]["readable"] is False
