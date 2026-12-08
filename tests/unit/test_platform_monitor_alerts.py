"""Platform alerts: critical exactly when the board shows Containers or
Server resources down, warnings for the rest, quiet during a deploy, with
start and clear times a poller can follow."""

from __future__ import annotations

import pytest

from stonks.platform_monitor.alerts import (
    CATALOGUE,
    NEVER_HOURS,
    AlertBook,
    Flag,
    hours_to_floor,
)
from stonks.platform_monitor.board import Assessor
from stonks.platform_monitor.collector import Collector
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.settings import MonitorSettings
from stonks.platform_monitor.sources.base import ResourceSource
from stonks.platform_monitor.store import HistoryStore

BRIDGE = "http://127.0.0.1:8097"


def _host(at, ram=8.0, disk=50.0, vm=1.0):
    return SourceReading(
        source="host",
        measured_at=at,
        metrics={
            "host.ram_available_gb": ram,
            "host.cpu_pct": 10.0,
            "host.disk.c.free_pct": disk,
            "host.vm_running": vm,
        },
    )


def _containers(at, services, ok=True):
    return SourceReading(source="containers", measured_at=at, ok=ok, detail={"services": services})


def _api(**kw):
    return {
        "name": "stonks-api-1",
        "service": "api",
        "state": "running",
        "health": "healthy",
        "mem_pct": 50.0,
    } | kw


def _deploy(at, updating=True):
    return SourceReading(
        source="deploy", measured_at=at, detail={"updating": updating, "phase": "swapping"}
    )


def _kinds(assessor):
    return {(f.kind, f.subject, f.level) for f in assessor.flags}


# ---- the catalogue --------------------------------------------------------------------------


def test_every_kind_has_a_level_and_fixed_words():
    for kind in CATALOGUE.values():
        assert kind.level in ("critical", "warning")
        assert kind.title and kind.body
        assert "$" not in kind.title + kind.body


def test_an_unknown_kind_is_refused():
    with pytest.raises(ValueError):
        Flag("made_up")


# ---- resources ------------------------------------------------------------------------------


def test_a_nearly_full_disk_is_critical_after_its_hold():
    a = Assessor(MonitorSettings())
    a.assess({"host": _host(0, disk=8.0)}, 0)
    assert a.flags == []
    parts = a.assess({"host": _host(300, disk=8.0)}, 300)
    assert parts["resources"].state == "down"
    assert ("disk_full", "c", "critical") in _kinds(a)


def test_a_filling_disk_is_a_warning():
    a = Assessor(MonitorSettings())
    a.assess({"host": _host(0, disk=13.0)}, 0)
    parts = a.assess({"host": _host(600, disk=13.0)}, 600)
    assert parts["resources"].state == "degraded"
    assert _kinds(a) == {("disk_low", "c", "warning")}


def test_low_host_ram_is_only_a_warning_never_down():
    a = Assessor(MonitorSettings())
    for at in (0, 600, 1200):
        parts = a.assess({"host": _host(at, ram=0.1)}, at)
    assert parts["resources"].state == "degraded"
    assert _kinds(a) == {("host_ram_low", None, "warning")}


@pytest.mark.parametrize(
    ("skew", "hold", "kind", "level"),
    [(45.0, 120, "clock_wrong", "critical"), (5.0, 300, "clock_skew", "warning")],
)
def test_clock_skew_levels(skew, hold, kind, level):
    a = Assessor(MonitorSettings())
    for at in (0, hold):
        clock = SourceReading(source="clock", measured_at=at, metrics={"clock.skew_seconds": skew})
        a.assess({"host": _host(at), "clock": clock}, at)
    assert (kind, None, level) in _kinds(a)


# ---- containers -------------------------------------------------------------------------------


def test_a_missing_service_is_critical_after_the_hold_and_clears():
    a = Assessor(MonitorSettings(bridge_url=BRIDGE))
    a.assess({"containers": _containers(0, [])}, 0)
    assert a.flags == []
    a.assess({"containers": _containers(180, [])}, 180)
    assert _kinds(a) == {("container_down", "api", "critical")}
    a.assess({"containers": _containers(200, [_api()])}, 200)
    assert a.flags == []


def test_nothing_is_critical_while_a_deploy_runs():
    a = Assessor(MonitorSettings(bridge_url=BRIDGE, container_down_hold_seconds=0))
    readings = {
        "containers": _containers(0, [_api(state="exited", crashes_recent=5)]),
        "deploy": _deploy(0),
    }
    parts = a.assess(readings, 0)
    assert parts["containers"].state == "degraded"
    assert a.flags == []


def test_an_oom_kill_and_a_crash_loop_are_critical():
    a = Assessor(MonitorSettings(bridge_url=BRIDGE))
    rows = [
        _api(),
        _api(name="stonks-lab-1", service="lab-worker", crashes_recent=3, ooms_recent=1),
    ]
    a.assess({"containers": _containers(0, rows)}, 0)
    kinds = _kinds(a)
    assert ("oom_kill", "lab-worker", "critical") in kinds
    assert ("crash_loop", "lab-worker", "critical") in kinds


def test_a_service_near_its_memory_limit_is_a_warning():
    a = Assessor(MonitorSettings(bridge_url=BRIDGE))
    for at in (0, 600):
        a.assess({"containers": _containers(at, [_api(mem_pct=95.0)])}, at)
    assert _kinds(a) == {("container_memory", "api", "warning")}


def test_a_gone_vm_and_a_silent_bridge_are_critical():
    a = Assessor(MonitorSettings(bridge_url=BRIDGE, vm_expected=True))
    for at in (0, 180):
        a.assess({"host": _host(at, vm=0.0), "containers": _containers(at, [], ok=False)}, at)
    kinds = {k for k, _, _ in _kinds(a)}
    assert {"vm_gone", "bridge_silent"} <= kinds


def test_critical_flags_match_a_down_part():
    """Gatus alerts on a down Containers or Server resources part, so every
    down there carries a critical flag and no critical flag comes without it."""
    cases = [
        {"host": _host(0, disk=5.0)},
        {"host": _host(0, ram=0.1)},
        {"containers": _containers(0, [])},
        {"containers": _containers(0, [_api(ooms_recent=1)])},
        {"containers": _containers(0, [_api(mem_pct=99.0)])},
        {"containers": _containers(0, [_api()])},
    ]
    for readings in cases:
        a = Assessor(
            MonitorSettings(bridge_url=BRIDGE, container_down_hold_seconds=0).model_copy(update={})
        )
        for at in (0, 10_000):
            stamped = {
                k: SourceReading(
                    source=v.source, measured_at=at, ok=v.ok, metrics=v.metrics, detail=v.detail
                )
                for k, v in readings.items()
            }
            parts = a.assess(stamped, at)
        down = parts["containers"].state == "down" or parts["resources"].state == "down"
        critical = any(f.level == "critical" for f in a.flags)
        assert down == critical, readings


# ---- warnings that never change a part -----------------------------------------------------


def test_an_error_spike_in_a_log_is_a_warning():
    a = Assessor(MonitorSettings())
    for at in (0, 300):
        logs = SourceReading(
            source="logs", measured_at=at, metrics={"logs.app.errors": 40.0, "logs.app.warnings": 1}
        )
        parts = a.assess({"host": _host(at), "logs": logs}, at)
    assert parts["resources"].state == "up"
    assert _kinds(a) == {("error_spike", "app", "warning")}


def test_a_disk_trend_warns_before_the_disk_is_low():
    a = Assessor(MonitorSettings())
    a.assess({"host": _host(0)}, 0, {"c": 40.0})
    parts = a.assess({"host": _host(1800)}, 1800, {"c": 40.0})
    assert parts["resources"].state == "up"
    assert _kinds(a) == {("disk_trend", "c", "warning")}
    a.assess({"host": _host(1900)}, 1900, {"c": NEVER_HOURS})
    assert a.flags == []


def test_hours_to_floor():
    hour = 3600.0
    falling = [(i * hour, 50.0 - i) for i in range(7)]  # 1 point per hour
    assert hours_to_floor(falling, 10.0, 6 * hour) == pytest.approx(34.0)
    assert hours_to_floor(falling, 10.0, 12 * hour) is None  # too short a span
    flat = [(i * hour, 50.0) for i in range(7)]
    assert hours_to_floor(flat, 10.0, 6 * hour) == NEVER_HOURS
    assert hours_to_floor([(0, 9.0), (hour, 9.0), (7 * hour, 8.0)], 10.0, hour) == 0.0


# ---- the book -------------------------------------------------------------------------------


def test_the_book_keeps_start_times_and_clear_edges():
    book = AlertBook()
    disk = Flag("disk_full", "c")
    book.update([disk], 100)
    book.update([disk, Flag("host_ram_low")], 200)
    active = book.to_json(200, False)["active"]
    assert [x["key"] for x in active] == ["disk_full:c", "host_ram_low"]  # critical first
    assert active[0]["since"].startswith("1970-01-01T00:01:40")
    assert active[0]["body"] == "Disk c has less than a tenth of its space free."
    book.update([Flag("host_ram_low")], 300)
    out = book.to_json(300, True)
    assert out["updating"] is True
    assert [x["key"] for x in out["active"]] == ["host_ram_low"]
    assert out["cleared"][0]["key"] == "disk_full:c"
    assert out["cleared"][0]["cleared_at"].startswith("1970-01-01T00:05:00")
    book.update([], 300 + 25 * 3600)
    assert [x["key"] for x in book.cleared()] == ["host_ram_low"]


# ---- the collector --------------------------------------------------------------------------


class _Host(ResourceSource):
    key = "host"

    def __init__(self, settings, disk):
        super().__init__(settings)
        self.disk = disk

    def every_seconds(self) -> float:
        return 15.0

    def collect(self, now: float) -> SourceReading:
        return _host(now, disk=self.disk)


def test_the_collector_fits_the_disk_trend_from_history(tmp_path):
    settings = MonitorSettings(home=tmp_path, disk_trend_every_seconds=30)
    store = HistoryStore(tmp_path / "h.sqlite", 7, 64)
    try:
        hour = 3600.0
        for i in range(10):  # 1 point an hour, losing 1 % an hour, now at 41 %
            store.write(i * hour, {"host.disk.c.free_pct": 50.0 - i})
        clock = {"now": 9 * hour}
        collector = Collector(settings, [_Host(settings, 41.0)], store, clock=lambda: clock["now"])
        collector.run_sync()
        assert collector._disk_hours["c"] == pytest.approx(31.0)
        clock["now"] += 1800
        collector.run_sync()
        out = collector.alerts_json()
        assert [x["key"] for x in out["active"]] == ["disk_trend:c"]
        assert out["updating"] is False
    finally:
        store.close()
