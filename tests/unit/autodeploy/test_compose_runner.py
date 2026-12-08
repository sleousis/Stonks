"""The Compose runner (REQ-OPS-CD-63): commands through ``wsl.exe --exec``
with no shell, migrate before up, a stop only after the drain and never a
kill, and the start state the health gate reads."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stonks.autodeploy.contract import (
    CURRENT_POINTER,
    LAUNCHER_FILE,
    RETIRED_NATIVE_FILE,
    STOP_FILE,
    LauncherStatus,
    ReleasePointer,
)
from stonks.autodeploy.files import read_model, write_json
from stonks.autodeploy.runner import RunnerError, ScheduledTaskRunner
from stonks.autodeploy.runner_compose import ComposeRunner, WslDocker, image_env
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import RunResult

from .fakes import FakeClock, FakeShell

SHA = "b" * 40
DIGEST = "sha256:" + "1" * 64
PREFIX = ["wsl.exe", "-d", "stonks", "--cd", "/opt/stonks/deploy", "--exec"]
COMPOSE = ["docker", "compose", "-p", "stonks", "-f", "compose.yaml", "-f", "compose.pc.yaml"]


def _pointer(**extra) -> ReleasePointer:
    data = {
        "sha": SHA,
        "path": f"ghcr.io/sleousis/stonks@{DIGEST}",
        "image": "ghcr.io/sleousis/stonks",
        "digest": DIGEST,
    }
    data.update(extra)
    return ReleasePointer(**data)


def _runner(tmp_path: Path, shell: FakeShell | None = None, **settings) -> ComposeRunner:
    home = tmp_path / "home"
    home.mkdir(exist_ok=True)
    return ComposeRunner(
        home=home,
        shell=shell or FakeShell(),
        clock=FakeClock(),
        settings=DeploySettings(runner="compose", **settings),
    )


def _after_exec(args: list[str]) -> list[str]:
    """The docker part of a command, without the wsl prefix and env."""
    assert args[: len(PREFIX)] == PREFIX, args
    rest = args[len(PREFIX) :]
    if rest[0] == "env":
        rest = rest[rest.index("docker") :]
    return rest


def _all_commands_are_safe(shell: FakeShell) -> None:
    for args in shell.commands():
        docker = _after_exec(args)
        assert "kill" not in docker and "--force" not in docker, docker
        assert "rm" not in docker and "down" not in docker, docker
        if "inspect" in docker:
            # Only the restart count, never the env (containers plan fix 3).
            assert docker[docker.index("inspect") + 1 : docker.index("inspect") + 3] == [
                "--format",
                "{{.RestartCount}}",
            ]


def test_commands_go_through_wsl_exec_with_no_shell(tmp_path: Path) -> None:
    """``--exec`` runs docker with no Linux shell, so ``|`` or ``{{`` in an
    argument is never interpreted."""
    docker = WslDocker(FakeShell(), DeploySettings())
    args = docker.compose_args(["ps"], env={"B": "2", "A": "1"})
    assert args[: len(PREFIX)] == PREFIX
    assert args[len(PREFIX) : len(PREFIX) + 3] == ["env", "A=1", "B=2"]
    assert args[len(PREFIX) + 3 :] == [*COMPOSE, "ps"]
    assert "--" not in args and "sh" not in args and "bash" not in args


def test_image_env_names_the_digest_and_the_await_id() -> None:
    env = image_env(_pointer(await_release="dep-1"))
    assert env == {
        "STONKS_IMAGE": "ghcr.io/sleousis/stonks",
        "STONKS_IMAGE_TAG": f"sha-{SHA}@{DIGEST}",
        "STONKS_DEPLOY_AWAIT_RELEASE": "dep-1",
    }
    assert image_env(_pointer())["STONKS_DEPLOY_AWAIT_RELEASE"] == ""
    with pytest.raises(RunnerError):
        image_env(_pointer(digest=None))


def test_start_migrates_then_starts_the_digest_and_waits(tmp_path: Path) -> None:
    shell = FakeShell()
    runner = _runner(tmp_path, shell)
    write_json(runner.home / CURRENT_POINTER, _pointer())
    write_json(
        runner.home / LAUNCHER_FILE,
        LauncherStatus(phase="exited", sha="a" * 40, start_count=4, at=runner.clock.now()),
    )
    runner.start()
    docker = [_after_exec(a) for a in shell.commands()]
    assert docker[0] == [*COMPOSE, "run", "--rm", "--no-deps", "migrate"]
    assert docker[1] == [*COMPOSE, "up", "-d", "--no-deps", "--wait", "api"]
    for args in shell.commands():
        assert f"STONKS_IMAGE_TAG=sha-{SHA}@{DIGEST}" in args
    status = read_model(runner.home / LAUNCHER_FILE, LauncherStatus)
    assert status is not None and status.phase == "serving"
    assert status.sha == SHA and status.start_count == 5
    _all_commands_are_safe(shell)


def test_failed_migration_starts_nothing(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "migrate" in a, RunResult(1, "", "migration 090 failed"))
    runner = _runner(tmp_path, shell)
    write_json(runner.home / CURRENT_POINTER, _pointer())
    with pytest.raises(RunnerError, match="migration 090"):
        runner.start()
    assert not any("up" in _after_exec(a) for a in shell.commands())
    status = read_model(runner.home / LAUNCHER_FILE, LauncherStatus)
    assert status is not None and status.phase == "exited" and status.last_exit_code == 1


def test_start_refused_without_a_digest_or_while_stopped(tmp_path: Path) -> None:
    shell = FakeShell()
    runner = _runner(tmp_path, shell)
    write_json(runner.home / CURRENT_POINTER, _pointer(digest=None))
    with pytest.raises(RunnerError, match="digest"):
        runner.start()
    write_json(runner.home / CURRENT_POINTER, _pointer())
    (runner.home / STOP_FILE).parent.mkdir(parents=True, exist_ok=True)
    (runner.home / STOP_FILE).write_text("failed-down", encoding="utf-8")
    with pytest.raises(RunnerError, match="stop"):
        runner.start()
    assert shell.commands() == []


def test_stop_drained_gives_the_full_grace_and_never_kills(tmp_path: Path) -> None:
    """Containers plan fix 6: ``-t 720`` (the api's 12 minute grace), and an
    exit code that does not read as "stopped by the owner"."""
    shell = FakeShell()
    runner = _runner(tmp_path, shell)
    write_json(runner.home / CURRENT_POINTER, _pointer())
    write_json(
        runner.home / LAUNCHER_FILE,
        LauncherStatus(phase="serving", sha=SHA, start_count=2, at=runner.clock.now()),
    )
    runner.stop_drained()
    assert [_after_exec(a) for a in shell.commands()] == [[*COMPOSE, "stop", "-t", "720", "api"]]
    status = read_model(runner.home / LAUNCHER_FILE, LauncherStatus)
    assert status is not None and status.phase == "exited"
    assert status.last_exit_code is None and status.start_count == 2
    _all_commands_are_safe(shell)


def test_failed_stop_raises(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(lambda a: "stop" in a, RunResult(124, "", "timed out"))
    runner = _runner(tmp_path, shell)
    with pytest.raises(RunnerError, match="compose stop failed"):
        runner.stop_drained()


def test_force_stop_is_refused_and_runs_nothing(tmp_path: Path) -> None:
    shell = FakeShell()
    runner = _runner(tmp_path, shell)
    with pytest.raises(RunnerError):
        runner.force_stop("admin Force")
    assert shell.commands() == []
    assert runner.exits_by_itself is False


@pytest.mark.parametrize(
    "ps_output",
    [
        json.dumps([{"ID": "c1", "Service": "api", "State": "running"}]),
        json.dumps({"ID": "c1", "Service": "api", "State": "running"}) + "\n",
    ],
)
def test_running_reads_compose_ps(tmp_path: Path, ps_output: str) -> None:
    shell = FakeShell()
    shell.on(lambda a: "ps" in a, RunResult(0, ps_output, ""))
    assert _runner(tmp_path, shell).running() is True
    empty = FakeShell()
    assert _runner(tmp_path, empty).running() is False


def test_live_status_counts_docker_restarts_as_new_starts(tmp_path: Path) -> None:
    """A restart by Docker during the gate reads as a crash (CD-20)."""
    shell = FakeShell()
    shell.on(
        lambda a: "ps" in a,
        RunResult(0, json.dumps([{"ID": "c1", "Service": "api", "State": "running"}]), ""),
    )
    shell.on(lambda a: "inspect" in a, RunResult(0, "2\n", ""))
    runner = _runner(tmp_path, shell)
    write_json(
        runner.home / LAUNCHER_FILE,
        LauncherStatus(phase="serving", sha=SHA, start_count=3, at=runner.clock.now()),
    )
    status = runner.live_status()
    assert status is not None and status.start_count == 5 and status.phase == "serving"
    _all_commands_are_safe(shell)


def test_live_status_sees_an_exited_container(tmp_path: Path) -> None:
    shell = FakeShell()
    shell.on(
        lambda a: "ps" in a,
        RunResult(
            0, json.dumps([{"ID": "c1", "Service": "api", "State": "exited", "ExitCode": 3}]), ""
        ),
    )
    shell.on(lambda a: "inspect" in a, RunResult(0, "0", ""))
    runner = _runner(tmp_path, shell)
    write_json(
        runner.home / LAUNCHER_FILE,
        LauncherStatus(phase="serving", sha=SHA, start_count=1, at=runner.clock.now()),
    )
    status = runner.live_status()
    assert status is not None and status.phase == "exited" and status.last_exit_code == 3


def test_run_cli_runs_one_command_in_the_pointer_image(tmp_path: Path) -> None:
    shell = FakeShell()
    runner = _runner(tmp_path, shell)
    runner.run_cli(_pointer(), ["backup", "restore", "b1", "--data-dir", "/data"], timeout=60)
    (args,) = shell.commands()
    assert _after_exec(args) == [
        *COMPOSE,
        "run",
        "--rm",
        "--no-deps",
        "api",
        "stonks",
        "backup",
        "restore",
        "b1",
        "--data-dir",
        "/data",
    ]
    assert f"STONKS_IMAGE_TAG=sha-{SHA}@{DIGEST}" in args


def test_task_runner_refuses_to_start_a_retired_native_app(tmp_path: Path) -> None:
    """Containers plan fix 1: after the move the native app never starts."""
    shell = FakeShell()
    runner = ScheduledTaskRunner(shell, "Stonks app", tmp_path)
    marker = tmp_path / RETIRED_NATIVE_FILE
    marker.parent.mkdir(parents=True)
    marker.write_text("moved to Compose", encoding="utf-8")
    with pytest.raises(RunnerError, match="retired"):
        runner.start()
    assert shell.commands() == []
