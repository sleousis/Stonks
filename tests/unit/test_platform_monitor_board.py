"""The coarse board: part states with hold times, "updating" during a
deploy, and nothing a public page must not show."""

from __future__ import annotations

import re

import pytest

from stonks.platform_monitor.board import (
    MESSAGES,
    PART_NAMES,
    Assessor,
    PartView,
    board_json,
    monitoring_part,
)
from stonks.platform_monitor.readings import SourceReading
from stonks.platform_monitor.settings import MonitorSettings

BRIDGE = "http://127.0.0.1:8097"


def _host(at, ram=8.0, disk=50.0, cpu=10.0, vm=1.0, rss=60.0):
    return SourceReading(
        source="host",
        measured_at=at,
        metrics={
            "host.ram_available_gb": ram,
            "host.cpu_pct": cpu,
            "host.disk.c.free_pct": disk,
            "host.vm_running": vm,
            "host.monitor_rss_mb": rss,
        },
    )


def _containers(at, services, ok=True):
    return SourceReading(
        source="containers",
        measured_at=at,
        ok=ok,
        detail={"services": services},
    )


def _api(**kw):
    return {
        "name": "stonks-api-1",
        "service": "api",
        "state": "running",
        "health": "healthy",
        "mem_pct": 50.0,
    } | kw


def _deploy(at, updating, phase="swapping", paused=False, silent=False):
    return SourceReading(
        source="deploy",
        measured_at=at,
        detail={"updating": updating, "phase": phase, "paused": paused, "silent": silent},
    )


def _settings(**kw):
    return MonitorSettings(**kw)


# ---- resources ---------------------------------------------------------------------------


def test_resources_go_down_only_after_the_disk_hold_time():
    assessor = Assessor(_settings())
    assert assessor.assess({"host": _host(0, disk=8.0)}, 0)["resources"].state == "up"
    # degraded (15 %) holds 600 s, down (10 %) holds 300 s
    assert assessor.assess({"host": _host(300, disk=8.0)}, 300)["resources"].state == "down"
    assert assessor.assess({"host": _host(400, disk=11.0)}, 400)["resources"].state == "down"
    assert assessor.assess({"host": _host(500, disk=30.0)}, 500)["resources"].state == "up"


def test_low_ram_is_degraded_after_its_hold():
    assessor = Assessor(_settings())
    assessor.assess({"host": _host(0, ram=0.8)}, 0)
    part = assessor.assess({"host": _host(600, ram=0.8)}, 600)["resources"]
    assert part.state == "degraded"
    assert any("RAM" in r for r in part.reasons)


def test_clock_skew_past_thirty_seconds_is_down():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    clock = SourceReading(source="clock", measured_at=0, metrics={"clock.skew_seconds": -45.0})
    assessor.assess({"host": _host(0), "clock": clock}, 0)
    clock = SourceReading(source="clock", measured_at=120, metrics={"clock.skew_seconds": -45.0})
    assert assessor.assess({"host": _host(120), "clock": clock}, 120)["resources"].state == "down"


def test_no_host_reading_is_unknown():
    assert Assessor(_settings()).assess({}, 0)["resources"].state == "unknown"


# ---- containers --------------------------------------------------------------------------


def test_containers_are_off_without_a_bridge():
    assert Assessor(_settings()).assess({"host": _host(0)}, 0)["containers"].state == "off"


def test_a_missing_expected_service_waits_then_goes_down():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    first = assessor.assess({"containers": _containers(0, [])}, 0)["containers"]
    assert first.state == "degraded"
    later = assessor.assess({"containers": _containers(180, [])}, 180)["containers"]
    assert later.state == "down"
    back = assessor.assess({"containers": _containers(200, [_api()])}, 200)["containers"]
    assert back.state == "up"


def test_an_unhealthy_service_is_down_after_the_hold():
    assessor = Assessor(_settings(bridge_url=BRIDGE, container_down_hold_seconds=0))
    part = assessor.assess({"containers": _containers(0, [_api(health="unhealthy")])}, 0)
    assert part["containers"].state == "down"


def test_a_service_still_starting_is_degraded():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    part = assessor.assess({"containers": _containers(0, [_api(health="starting")])}, 0)
    assert part["containers"].state == "degraded"


def test_a_deploy_in_progress_turns_down_into_degraded():
    assessor = Assessor(_settings(bridge_url=BRIDGE, container_down_hold_seconds=0))
    readings = {"containers": _containers(0, []), "deploy": _deploy(0, True)}
    part = assessor.assess(readings, 0)["containers"]
    assert part.state == "degraded"
    assert any("updating" in r for r in part.reasons)


def test_an_update_with_everything_running_still_says_updating():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    readings = {"containers": _containers(0, [_api()]), "deploy": _deploy(0, True)}
    assert assessor.assess(readings, 0)["containers"].state == "degraded"


def test_a_crash_loop_or_an_oom_kill_is_down():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    loop = assessor.assess({"containers": _containers(0, [_api(crashes_recent=3)])}, 0)
    assert loop["containers"].state == "down"
    oom = Assessor(_settings(bridge_url=BRIDGE)).assess(
        {"containers": _containers(0, [_api(ooms_recent=1)])}, 0
    )
    assert oom["containers"].state == "down"


def test_memory_near_the_limit_is_degraded_after_its_hold():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    assessor.assess({"containers": _containers(0, [_api(mem_pct=95.0)])}, 0)
    part = assessor.assess({"containers": _containers(600, [_api(mem_pct=95.0)])}, 600)
    assert part["containers"].state == "degraded"


def test_an_unreachable_bridge_goes_down_after_the_hold():
    assessor = Assessor(_settings(bridge_url=BRIDGE))
    assert (
        assessor.assess({"containers": _containers(0, [], ok=False)}, 0)["containers"].state
        == "degraded"
    )
    assert (
        assessor.assess({"containers": _containers(180, [], ok=False)}, 180)["containers"].state
        == "down"
    )


def test_a_gone_vm_is_down_once_the_vm_is_expected():
    assessor = Assessor(
        _settings(bridge_url=BRIDGE, vm_expected=True, container_down_hold_seconds=0)
    )
    readings = {"host": _host(0, vm=0.0), "containers": _containers(0, [_api()])}
    assert assessor.assess(readings, 0)["containers"].state == "down"


# ---- GPU ---------------------------------------------------------------------------------


def test_gpu_is_off_when_none_is_found_in_auto_mode():
    reading = SourceReading(source="gpu", measured_at=0, available=False)
    assert Assessor(_settings()).assess({"gpu": reading}, 0)["model_server"].state == "off"
    assert Assessor(_settings(gpu="on")).assess({"gpu": reading}, 0)["model_server"].state == "down"
    assert Assessor(_settings(gpu="off")).assess({"gpu": reading}, 0)["model_server"].state == "off"


def test_a_failing_gpu_turns_down_after_three_missed_reads():
    assessor = Assessor(_settings())
    bad = SourceReading(source="gpu", measured_at=0, ok=False, error="OSError")
    assert assessor.assess({"gpu": bad}, 0)["model_server"].state == "unknown"
    bad = SourceReading(source="gpu", measured_at=45, ok=False, error="OSError")
    assert assessor.assess({"gpu": bad}, 45)["model_server"].state == "down"


def test_a_hot_gpu_is_down_after_its_short_hold():
    assessor = Assessor(_settings())
    hot = SourceReading(
        source="gpu", measured_at=0, metrics={"gpu.temp_c": 97.0, "gpu.vram_used_pct": 10.0}
    )
    assessor.assess({"gpu": hot}, 0)
    hot = SourceReading(
        source="gpu", measured_at=60, metrics={"gpu.temp_c": 97.0, "gpu.vram_used_pct": 10.0}
    )
    assert assessor.assess({"gpu": hot}, 60)["model_server"].state == "down"


# ---- monitoring --------------------------------------------------------------------------


def test_monitoring_is_down_when_no_pass_finished_recently():
    settings = _settings()
    assert monitoring_part(settings, {}, [], heartbeat=0.0, now=500.0).state == "down"
    assert monitoring_part(settings, {}, [], heartbeat=None, now=0.0).state == "unknown"


def test_monitoring_is_degraded_by_a_failing_source_or_its_own_memory():
    settings = _settings()
    failing = {"host": _host(0), "gpu": SourceReading(source="gpu", measured_at=0, ok=False)}
    assert monitoring_part(settings, failing, ["host", "gpu"], 0.0, 1.0).state == "degraded"
    heavy = {"host": _host(0, rss=400.0)}
    assert monitoring_part(settings, heavy, ["host"], 0.0, 1.0).state == "degraded"
    fine = {"host": _host(0)}
    assert monitoring_part(settings, fine, ["host"], 0.0, 1.0).state == "up"


# ---- the public board --------------------------------------------------------------------

ALLOWED_KEYS = {"name", "group", "state", "message", "measured_at", "age_seconds", "refreshing"}


@pytest.mark.parametrize("state", ["up", "degraded", "down", "off", "unknown"])
def test_the_board_holds_states_and_fixed_sentences_only(state):
    parts = {
        key: PartView(state, 1_796_000_000.0, ("api out of memory", "disk c: down"))
        for key in PART_NAMES
    }
    board = board_json(parts, 1_796_000_010.0)
    assert set(board) == {"checked_at", "overall", "updating", "components"}
    assert set(board["components"]) == {
        "containers",
        "resources",
        "model_server",
        "updates",
        "monitoring",
    }
    for key, component in board["components"].items():
        assert set(component) == ALLOWED_KEYS
        assert component["group"] == "platform"
        assert component["name"] == PART_NAMES[key]
        assert component["message"] == MESSAGES[key][state]
    text = str(board)
    assert "api" not in text.replace("platform", "").replace("rapid", "")
    assert "out of memory" not in text


def test_no_board_sentence_carries_a_figure_a_host_or_a_path():
    for messages in MESSAGES.values():
        for message in messages.values():
            assert not re.search(r"\d", message)
            assert not re.search(r"[/\\:@]", message)


def test_overall_follows_the_app_board_rules():
    def parts(*states):
        return {k: PartView(s, None) for k, s in zip(PART_NAMES, states, strict=False)}

    assert board_json(parts("up", "up", "off", "up"), 0)["overall"] == "up"
    assert board_json(parts("up", "unknown", "off", "up"), 0)["overall"] == "degraded"
    assert board_json(parts("down", "up", "up", "up"), 0)["overall"] == "down"


# ---- AI model server and updates --------------------------------------------------------


def _procs(at, count):
    return SourceReading(
        source="host",
        measured_at=at,
        metrics={"host.ram_available_gb": 8.0},
        detail={"processes": [{"name": "ollama", "count": count, "rss_mb": 1.0}]},
    )


def test_a_missing_native_model_server_waits_then_goes_down():
    assessor = Assessor(_settings(gpu="off", model_server_process="ollama"))
    assert assessor.assess({"host": _procs(0, 1)}, 0)["model_server"].state == "up"
    assert assessor.assess({"host": _procs(10, 0)}, 10)["model_server"].state == "degraded"
    assert assessor.assess({"host": _procs(190, 0)}, 190)["model_server"].state == "down"


def test_the_model_server_container_counts_too():
    assessor = Assessor(
        _settings(gpu="off", bridge_url=BRIDGE, model_server_service="model-server")
    )
    row = {"name": "stonks-model-server-1", "service": "model-server", "state": "running"}
    part = assessor.assess({"containers": _containers(0, [_api(), row])}, 0)["model_server"]
    assert part.state == "up"


def test_no_gpu_and_no_model_server_is_off():
    assert Assessor(_settings(gpu="off")).assess({}, 0)["model_server"].state == "off"


def test_updates_follow_the_deployer_phase():
    settings = _settings(deploy_state_path="state.json")
    assessor = Assessor(settings)
    assert assessor.assess({}, 0)["updates"].state == "unknown"
    assert assessor.assess({"deploy": _deploy(0, False, "idle")}, 0)["updates"].state == "up"
    assert assessor.assess({"deploy": _deploy(0, True, "swapping")}, 0)["updates"].state == "up"
    assert (
        assessor.assess({"deploy": _deploy(0, False, "deferred")}, 0)["updates"].state == "degraded"
    )
    paused = _deploy(0, False, "idle", paused=True)
    assert assessor.assess({"deploy": paused}, 0)["updates"].state == "degraded"
    failed = _deploy(0, False, "failed_down")
    assert assessor.assess({"deploy": failed}, 0)["updates"].state == "down"
    assert Assessor(_settings()).assess({}, 0)["updates"].state == "off"


def _flags(assessor):
    return [(f.kind, f.subject) for f in assessor.flags]


def test_a_silent_deployer_never_reads_as_updates_going_in():
    """Degraded at once, and one warning after the hold time (a PC that just
    woke up has an old state file for a moment)."""
    assessor = Assessor(_settings(deploy_state_path="state.json"))
    for phase, state in (("idle", "degraded"), ("building", "degraded"), ("failed_down", "down")):
        part = assessor.assess({"deploy": _deploy(0, False, phase, silent=True)}, 0)["updates"]
        assert part.state == state, phase
    assert _flags(assessor) == []
    assessor.assess({"deploy": _deploy(180, False, "idle", silent=True)}, 180)
    assert _flags(assessor) == [("deployer_silent", None)]
    part = assessor.assess({"deploy": _deploy(210, False, "idle")}, 210)["updates"]
    assert part.state == "up" and _flags(assessor) == []


def _with_disks(at, readable, free=50.0):
    host = _host(at)
    host.detail["disks"] = [
        {"key": "c", "path": "C:\\", "readable": True},
        {"key": "e", "path": "E:\\", "readable": readable},
    ]
    if readable:
        host.metrics["host.disk.e.free_pct"] = free
    return host


def test_a_watched_disk_that_is_gone_is_degraded_and_warns_after_the_hold():
    assessor = Assessor(_settings())
    part = assessor.assess({"host": _with_disks(0, False)}, 0)["resources"]
    assert part.state == "degraded"
    assert any("disk e" in r for r in part.reasons)
    assert _flags(assessor) == []
    assessor.assess({"host": _with_disks(180, False)}, 180)
    assert _flags(assessor) == [("disk_missing", "e")]
    part = assessor.assess({"host": _with_disks(195, True)}, 195)["resources"]
    assert part.state == "up" and _flags(assessor) == []


def test_the_board_carries_the_updating_flag():
    parts = {k: PartView("up", None) for k in PART_NAMES}
    assert board_json(parts, 0, updating=True)["updating"] is True
    assert board_json(parts, 0)["updating"] is False
