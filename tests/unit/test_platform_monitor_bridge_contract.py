"""The monitor reads the real ``stonks.ops.monitor_bridge`` server (with a
fake Docker behind it), so a change to either side's contract fails here."""

from __future__ import annotations

import threading
from typing import Any

from stonks.ops.monitor_bridge import EventCounter, make_server
from stonks.platform_monitor.settings import MonitorSettings
from stonks.platform_monitor.sources.clock import ClockSource
from stonks.platform_monitor.sources.containers import ContainersSource

TOKEN = "bridge-token-" + "k" * 24
SECRET = "FAKE-SECRET-0123456789"


class FakeDocker:
    def __init__(self) -> None:
        self.paths: list[str] = []

    def get(self, path: str) -> Any:
        self.paths.append(path)
        if path.startswith("/_ping"):
            return "OK"
        if path.startswith("/containers/json"):
            return [
                {
                    "Id": "a" * 64,
                    "Names": ["/stonks-api-1"],
                    "Image": "ghcr.io/x/stonks:sha-1",
                    "State": "running",
                    "Status": "Up 2 hours (healthy)",
                    "Labels": {
                        "com.docker.compose.project": "stonks",
                        "com.docker.compose.service": "api",
                    },
                    "Env": [f"KEY={SECRET}"],
                }
            ]
        if "/stats" in path:
            return {
                "cpu_stats": {"cpu_usage": {"total_usage": 2000}, "system_cpu_usage": 20000, "online_cpus": 2},
                "precpu_stats": {"cpu_usage": {"total_usage": 1000}, "system_cpu_usage": 10000},
                "memory_stats": {"usage": 900, "limit": 1000, "stats": {"inactive_file": 0}},
                "networks": {"eth0": {"rx_bytes": 10, "tx_bytes": 20}},
                "blkio_stats": {"io_service_bytes_recursive": []},
                "pids_stats": {"current": 5},
            }  # fmt: skip
        raise AssertionError(path)


def test_the_monitor_reads_the_real_bridge(tmp_path):
    counter = EventCounter()
    for action, code in (("start", None), ("die", "137"), ("start", None)):
        attrs = {"name": "stonks-api-1"} | ({"exitCode": code} if code else {})
        counter.feed({"Type": "container", "Action": action, "Actor": {"Attributes": attrs}})
    server = make_server("127.0.0.1", 0, client=FakeDocker(), counter=counter, token=TOKEN)  # type: ignore[arg-type]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{server.server_address[1]}"
        settings = MonitorSettings(home=tmp_path, bridge_url=url)
        source = ContainersSource(settings, token=TOKEN)
        reading = source.collect(1000.0)
        assert reading.ok, reading.error
        (row,) = reading.detail["services"]
        assert row["service"] == "api"
        assert row["state"] == "running"
        assert row["health"] == "healthy"
        assert row["mem_pct"] == 90.0
        assert row["cpu_pct"] == 20.0
        assert row["last_exit_code"] == 137
        assert SECRET not in str(reading.to_json())

        assert ContainersSource(settings, token="").collect(1.0).ok is False  # 401 without it

        clock = ClockSource(settings).collect(1000.0)
        assert clock.ok, clock.error
        assert abs(clock.metrics["clock.skew_seconds"]) < 2
    finally:
        server.shutdown()
        server.server_close()
