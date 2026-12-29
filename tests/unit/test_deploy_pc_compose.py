"""The owner's PC overlay (deploy/compose.pc.yaml), the migrate and
monitoring services and the WSL timers (containers plan, lane E)."""

from __future__ import annotations

import configparser
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
DEPLOY = ROOT / "deploy"
PC = DEPLOY / "pc"


class _Loader(yaml.SafeLoader):
    """Reads Compose's `!override` and `!reset` tags as plain values."""


def _tagged(loader: yaml.SafeLoader, suffix: str, node: yaml.Node) -> object:
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return loader.construct_scalar(node)  # type: ignore[arg-type]


_Loader.add_multi_constructor("!", _tagged)


def _load(name: str) -> dict:
    return yaml.load((DEPLOY / name).read_text(encoding="utf-8"), Loader=_Loader)


def _base() -> dict:
    return _load("compose.yaml")["services"]


def _pc() -> dict:
    return _load("compose.pc.yaml")["services"]


def _default(value: object) -> str:
    text = str(value)
    return text.split(":-", 1)[1].rstrip("}") if ":-" in text else text


def _env_example() -> dict[str, str]:
    out: dict[str, str] = {}
    for line in (PC / "env.pc.example").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            out[key] = value
    return out


# ---- compose.pc.yaml ----------------------------------------------------------


def test_the_pc_overlay_only_names_services_the_base_file_has():
    assert set(_pc()) <= set(_base())


def test_the_api_publishes_only_loopback_port_8001():
    api = _pc()["api"]
    assert api["ports"] == ["127.0.0.1:8001:8000"]


def test_every_published_port_on_the_pc_binds_loopback_only():
    for name, svc in {**_base(), **_pc()}.items():
        for port in svc.get("ports", []):
            text = str(port)
            if name == "caddy":  # cloud only; off on the PC
                continue
            assert text.startswith("127.0.0.1:"), (name, text)


def test_app_containers_run_on_berlin_time_with_an_init_process():
    pc = _pc()
    for name in ("api", "migrate", "lab-worker"):
        assert pc[name]["init"] is True, name
        assert pc[name]["environment"]["TZ"] == "Europe/Berlin", name


def test_the_api_has_a_fixed_hostname_and_a_grace_period_longer_than_the_drain():
    api = _pc()["api"]
    assert api["hostname"] == "stonks-api"
    minutes = int(re.fullmatch(r"(\d+)m", api["stop_grace_period"]).group(1))
    # The signal drain waits up to 9 minutes (STONKS_SIGNAL_DRAIN_SECONDS).
    assert minutes >= 12


def test_the_api_runs_the_one_scheduler_in_process():
    assert _pc()["api"]["environment"]["STONKS_SCHEDULER_BACKEND"] == "in_process"


def test_the_scheduler_service_and_caddy_never_start_on_the_pc():
    pc = _pc()
    for name in ("scheduler", "caddy"):
        assert pc[name]["profiles"] == ["cloud"], name
    text = (DEPLOY / "compose.pc.yaml").read_text(encoding="utf-8")
    # `!override` replaces the base list; a plain list would be appended to
    # ["scheduler"], and COMPOSE_PROFILES=scheduler would still start it.
    assert re.search(r"scheduler:\n\s+profiles: !override", text)
    assert re.search(r"caddy:\n\s+profiles: !override", text)


def test_the_pc_env_example_turns_on_no_scheduler_and_uses_the_overlay():
    env = _env_example()
    assert env["COMPOSE_FILE"] == "compose.yaml:compose.pc.yaml"
    profiles = {p for p in env["COMPOSE_PROFILES"].split(",") if p}
    assert "scheduler" not in profiles
    assert env["STONKS_DATA_PATH"].startswith("/srv/")
    assert not env["STONKS_DATA_PATH"].startswith("/mnt/")


def test_the_pc_env_example_holds_no_secret():
    for key in _env_example():
        assert not re.search(r"KEY|TOKEN|SECRET|PASSWORD", key), key


def test_the_api_has_memory_cpu_and_duckdb_limits_and_disk_scratch():
    api = _pc()["api"]
    assert _default(api["mem_limit"]).endswith("g")
    assert float(_default(api["cpus"])) >= 1
    env = api["environment"]
    assert env["TMPDIR"].startswith("/data/")
    assert _default(env["STONKS_DUCKDB_MEMORY_LIMIT"]).endswith("GB")
    assert env["STONKS_DUCKDB_TEMP_DIRECTORY"].startswith("/data/")
    # DuckDB's own limit stays well under the container's.
    duck = float(_default(env["STONKS_DUCKDB_MEMORY_LIMIT"])[:-2])
    assert duck < float(_default(api["mem_limit"])[:-1])


def test_docker_logs_keep_ten_files_of_fifty_mb():
    """REQ-OPS-OBS-7: the same cap on the PC, the Compose stack and a server."""
    pc = _pc()["api"]["logging"]["options"]
    assert (pc["max-size"], pc["max-file"]) == ("50m", "10")
    base = (ROOT / "deploy" / "compose.yaml").read_text(encoding="utf-8")
    assert "max-size: 50m" in base and 'max-file: "10"' in base
    cloud = (ROOT / "deploy" / "cloud-init.yaml").read_text(encoding="utf-8")
    assert '"max-size": "50m", "max-file": "10"' in cloud


def test_the_pc_lab_worker_limits_match_its_pool():
    worker = _pc()["lab-worker"]
    assert _default(worker["cpus"]) == _default(worker["environment"]["STONKS_LAB_MAX_WORKERS"])
    assert _default(worker["mem_limit"]).endswith("g")
    assert worker["stop_grace_period"] == "5m"


def test_the_model_server_gets_the_gpu_on_loopback_and_one_model_at_a_time():
    server = _pc()["model-server"]
    assert server["gpus"] == "all"
    assert server["ports"] == ["127.0.0.1:11434:11434"]
    assert server["environment"]["OLLAMA_MAX_LOADED_MODELS"] == "1"


def test_the_model_server_unloads_an_idle_model_after_15_minutes():
    # Owner decision 2026-12-21: an idle assistant model gives its memory
    # back after 15 minutes (performance plan row 25).
    env = _pc()["model-server"]["environment"]
    assert _default(env["OLLAMA_KEEP_ALIVE"]) == "15m"


CHAT_OLLAMA_ENV = {
    "OLLAMA_FLASH_ATTENTION": "1",
    "OLLAMA_KV_CACHE_TYPE": "q8_0",
    "OLLAMA_NUM_PARALLEL": "1",
    "OLLAMA_MAX_LOADED_MODELS": "1",
    "OLLAMA_CONTEXT_LENGTH": "32768",
}


def test_the_model_server_runs_with_the_chats_settings_and_its_healthcheck_needs_them():
    """CHAT-PERF-3: the five Ollama settings are set, and the healthcheck
    fails when any is missing (``$$`` reaches the container as ``$``)."""
    server = _base()["model-server"]
    assert {k: server["environment"][k] for k in CHAT_OLLAMA_ENV} == CHAT_OLLAMA_ENV
    kind, script = server["healthcheck"]["test"]
    assert kind == "CMD-SHELL" and script.rstrip().endswith("ollama list")
    for name, value in CHAT_OLLAMA_ENV.items():
        assert f'[ "$${name}" = {value} ]' in script
    docs = (ROOT / "docs" / "deploy.md").read_text(encoding="utf-8")
    assert all(f"{k}={v}" in docs for k, v in CHAT_OLLAMA_ENV.items())


def test_restic_writes_its_repository_to_the_second_disk():
    restic = _pc()["restic"]
    assert any(str(v).endswith(":/repo") for v in restic["volumes"])
    assert "/mnt/e/" in restic["volumes"][0]


def test_no_pc_service_reads_a_second_env_file():
    for name, svc in _pc().items():
        assert "env_file" not in svc, name


# ---- compose.yaml: migrate, lab-worker healthcheck, pins ------------------------


def test_the_migrate_service_runs_db_init_once_behind_a_profile():
    migrate = _base()["migrate"]
    assert migrate["command"] == ["stonks", "db", "init"]
    assert migrate["profiles"] == ["migrate"]
    assert migrate["restart"] == "no"
    assert "data:/data" in migrate["volumes"]


def test_the_lab_worker_healthcheck_reads_its_alive_file():
    worker = _base()["lab-worker"]
    test = worker["healthcheck"]["test"]
    assert test[:5] == ["CMD", "python", "-m", "stonks.lab.offload", "alive"]
    assert worker["environment"]["STONKS_LAB_ALIVE_FILE"].startswith("/tmp/")
    assert "disable" not in worker["healthcheck"]


@pytest.mark.parametrize("name", ["model-server", "socket-proxy", "dozzle"])
def test_third_party_images_are_pinned_by_tag_and_digest(name):
    image = _base()[name]["image"]
    assert re.fullmatch(r"[\w./-]+:[\w.-]+@sha256:[0-9a-f]{64}", image), image
    assert ":latest" not in image


def test_the_model_server_matches_the_native_ollama_version():
    assert _base()["model-server"]["image"].startswith("ollama/ollama:0.40.21@")


def test_dependabot_leaves_the_model_server_version_alone():
    config = yaml.safe_load((ROOT / ".github" / "dependabot.yml").read_text(encoding="utf-8"))
    compose = next(u for u in config["updates"] if u["package-ecosystem"] == "docker-compose")
    assert {"dependency-name": "ollama/ollama"} in compose["ignore"]


# ---- monitoring profile ---------------------------------------------------------


def test_the_socket_proxy_is_read_only_and_reachable_from_no_host_port():
    proxy = _base()["socket-proxy"]
    assert proxy["profiles"] == ["monitoring"]
    assert "ports" not in proxy
    assert proxy["networks"] == ["monitoring"]
    assert "/var/run/docker.sock:/var/run/docker.sock:ro" in proxy["volumes"]
    env = proxy["environment"]
    assert env["POST"] == 0
    assert env["EXEC"] == 0
    assert env["CONTAINERS"] == 1
    networks = _load("compose.yaml")["networks"]
    assert networks["monitoring"]["internal"] is True


def test_only_the_bridge_and_dozzle_join_the_monitoring_network():
    members = {name for name, svc in _base().items() if "monitoring" in (svc.get("networks") or [])}
    assert members == {"socket-proxy", "monitor-bridge", "dozzle"}


def test_no_service_but_the_socket_proxy_mounts_the_docker_socket():
    for name, svc in {**_base(), **_pc()}.items():
        if name == "socket-proxy":
            continue
        for vol in svc.get("volumes", []):
            assert "docker.sock" not in str(vol), name


def test_the_bridge_gets_no_app_secrets_and_publishes_loopback_only():
    bridge = _base()["monitor-bridge"]
    assert bridge["profiles"] == ["monitoring"]
    assert "env_file" not in bridge
    assert bridge["command"] == ["python", "-m", "stonks.ops.monitor_bridge"]
    assert bridge["ports"] == ["127.0.0.1:8097:8097"]
    assert bridge["environment"]["MONITOR_BRIDGE_DOCKER"] == "tcp://socket-proxy:2375"
    assert _default(bridge["mem_limit"]) == "64m"


def test_dozzle_is_its_own_optional_profile_through_the_proxy_without_actions():
    dozzle = _base()["dozzle"]
    assert dozzle["profiles"] == ["dozzle"]
    assert "env_file" not in dozzle
    assert dozzle["ports"] == ["127.0.0.1:8095:8080"]
    env = dozzle["environment"]
    assert env["DOCKER_HOST"] == "tcp://socket-proxy:2375"
    assert env["DOZZLE_ENABLE_ACTIONS"] == "false"
    assert env["DOZZLE_ENABLE_SHELL"] == "false"


# ---- WSL: .wslconfig and systemd timers -----------------------------------------


def _ini(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser()
    parser.read_string(path.read_text(encoding="utf-8"))
    return parser


def test_the_wslconfig_example_matches_the_owner_decision():
    cfg = _ini(PC / "wslconfig.example")
    assert cfg["wsl2"]["memory"] == "18GB"
    assert cfg["wsl2"]["swap"] == "8GB"
    assert cfg["wsl2"]["networkingMode"] == "mirrored"
    assert cfg["general"]["instanceIdleTimeout"] == "-1"
    assert cfg["experimental"]["hostAddressLoopback"] == "true"
    assert cfg["experimental"]["autoMemoryReclaim"] == "gradual"
    # WSL 2.7.3 turns sparse VHDs off for data-corruption risk; the lake's
    # disk must not use one (engine setup, 2026-12-08).
    assert "sparseVhd" not in cfg["experimental"]


@pytest.mark.parametrize(
    ("timer", "calendar"),
    [
        ("stonks-backup.timer", "*-*-* 02:30:00 UTC"),
        ("stonks-restore-test.timer", "*-*-01 04:00:00 UTC"),
    ],
)
def test_the_timers_run_on_schedule_and_catch_up_after_downtime(timer, calendar):
    cfg = _ini(PC / "systemd" / timer)
    assert cfg["Timer"]["OnCalendar"] == calendar
    assert cfg["Timer"]["Persistent"] == "true"
    assert cfg["Install"]["WantedBy"] == "timers.target"


@pytest.mark.parametrize(
    ("service", "script"),
    [
        ("stonks-backup.service", "backup/backup.sh"),
        ("stonks-restore-test.service", "backup/restore-test.sh"),
    ],
)
def test_the_timer_services_run_the_existing_backup_scripts(service, script):
    cfg = _ini(PC / "systemd" / service)
    assert cfg["Service"]["Type"] == "oneshot"
    assert cfg["Service"]["ExecStart"] == f"@DEPLOY_DIR@/{script}"
    assert cfg["Service"]["User"] == "@USER@"
    assert (DEPLOY / script).exists()


BASH = shutil.which("bash")
needs_bash = pytest.mark.skipif(
    BASH is None or sys.platform == "win32", reason="needs a POSIX bash"
)


@needs_bash
def test_install_timers_fills_in_the_deploy_dir_and_user(tmp_path):
    out = subprocess.run(
        [BASH, str(PC / "install-timers.sh"), "root"],
        env={"PATH": "/usr/bin:/bin", "STONKS_UNIT_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    names = sorted(p.name for p in tmp_path.iterdir())
    assert names == [
        "stonks-backup.service",
        "stonks-backup.timer",
        "stonks-log-prune.service",
        "stonks-log-prune.timer",
        "stonks-restore-test.service",
        "stonks-restore-test.timer",
    ]
    service = (tmp_path / "stonks-backup.service").read_text()
    assert "@DEPLOY_DIR@" not in service
    assert "@USER@" not in service
    assert f"ExecStart={DEPLOY.resolve()}/backup/backup.sh" in service
    assert "User=root" in service


@needs_bash
def test_install_timers_needs_a_user(tmp_path):
    out = subprocess.run(
        [BASH, str(PC / "install-timers.sh")],
        env={"PATH": "/usr/bin:/bin", "STONKS_UNIT_DIR": str(tmp_path)},
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 2


def test_the_log_pruning_runs_daily_as_root_and_is_enabled():
    """REQ-QUAL-PRIV-5: Docker rotates by size only."""
    timer = _ini(PC / "systemd" / "stonks-log-prune.timer")
    assert timer["Timer"]["OnCalendar"] == "*-*-* 04:10:00 UTC"
    assert timer["Timer"]["Persistent"] == "true"
    service = _ini(PC / "systemd" / "stonks-log-prune.service")
    assert service["Service"]["User"] == "root"
    script = "scripts/prune-container-logs.sh"
    assert service["Service"]["ExecStart"] == f"@DEPLOY_DIR@/{script}"
    assert (DEPLOY / script).exists()
    assert "stonks-log-prune.timer" in (PC / "install-timers.sh").read_text(encoding="utf-8")
    assert script in (DEPLOY / "cloud-init.yaml").read_text(encoding="utf-8")


@needs_bash
def test_old_container_log_lines_are_blanked_and_new_ones_stay(tmp_path):
    def line(text, days):
        at = (datetime.now(UTC) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S.123456789Z")
        return json.dumps({"log": text, "stream": "stdout", "time": at}, separators=(",", ":"))

    log = tmp_path / "c1-json.log"
    log.write_text("\n".join([line("old", 120), line("older", 91), line("new", 1)]) + "\n")
    size = log.stat().st_size
    rotated = tmp_path / "c1-json.log.1"
    rotated.write_text(line("rotated", 130) + "\n")
    long_ago = (datetime.now(UTC) - timedelta(days=100)).timestamp()
    os.utime(rotated, (long_ago, long_ago))
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\n[ "$1" = ps ] && echo c1 || echo "{log}"\n')
    docker.chmod(0o755)

    out = subprocess.run(
        [BASH, str(DEPLOY / "scripts" / "prune-container-logs.sh")],
        env={"PATH": f"{docker.parent}:/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert out.returncode == 0, out.stderr
    assert not rotated.exists()
    # Same size and place: Docker may keep writing at its own offset.
    assert log.stat().st_size == size
    kept = [x for x in log.read_text().splitlines() if x.strip()]
    assert [json.loads(x)["log"] for x in kept] == ["new"]
