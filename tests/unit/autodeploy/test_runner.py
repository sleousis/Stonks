"""The scheduled task runner puts the dev checkout's own task back
(REQ-OPS-CD-36). No test calls the Task Scheduler."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.autodeploy.runner import (
    RunnerError,
    ScheduledTaskRunner,
    WindowsServiceRunner,
    build_runner,
)
from stonks.autodeploy.settings import DeploySettings
from stonks.autodeploy.system import RunResult

from .fakes import FakeShell


def test_the_saved_task_is_registered_again(tmp_path: Path) -> None:
    saved = tmp_path / "it's" / "app-task-original.xml"
    saved.parent.mkdir()
    shell = FakeShell()
    runner = ScheduledTaskRunner(shell, "Stonks app", saved_task=saved)
    assert not runner.has_original()
    with pytest.raises(RunnerError, match="no saved task"):
        runner.restore_original()
    assert shell.calls == []
    saved.write_text("<Task/>", encoding="utf-16")
    assert runner.has_original()
    runner.restore_original()
    commands = [c[-1] for c in shell.commands()]
    # The idle launcher ends first: a task instance still running would keep
    # the new definition from starting.
    assert commands[0].startswith("Stop-ScheduledTask")
    assert "Register-ScheduledTask -TaskName 'Stonks app'" in commands[1]
    assert str(saved).replace("'", "''") in commands[1]


def test_a_refused_registration_is_an_error(tmp_path: Path) -> None:
    saved = tmp_path / "app-task-original.xml"
    saved.write_text("<Task/>", encoding="utf-16")
    shell = FakeShell()
    shell.on(lambda a: "Register-" in a[-1], RunResult(1, "", "access denied"))
    with pytest.raises(RunnerError, match="access denied"):
        ScheduledTaskRunner(shell, saved_task=saved).restore_original()


# ---- the Windows service runner (REQ-OPS-CD-41, DEP-26) ----------------------


def _service_shell(status: str) -> FakeShell:
    shell = FakeShell()
    shell.on(lambda a: "Get-Service" in a[-1], RunResult(0, f"{status}\n", ""))
    return shell


def test_the_service_runner_reads_the_service_state() -> None:
    assert WindowsServiceRunner(_service_shell("Running")).running()
    assert not WindowsServiceRunner(_service_shell("Stopped")).running()


def test_the_service_runner_starts_only_a_stopped_service() -> None:
    shell = _service_shell("Stopped")
    WindowsServiceRunner(shell, "StonksApp").start()
    assert any(c[-1].startswith("Start-Service -Name 'StonksApp'") for c in shell.commands())
    running = _service_shell("Running")
    WindowsServiceRunner(running).start()
    assert not any("Start-Service" in c[-1] for c in running.commands())


def test_force_ends_the_service_process_tree_and_never_runs_the_drain_script() -> None:
    """A Force must not wait for ``stop-app.ps1`` (the drain): it ends the
    service's process, and Windows starts it again by its failure actions."""
    shell = _service_shell("Running")
    WindowsServiceRunner(shell, "StonksApp").force_stop("stuck")
    [command] = [c[-1] for c in shell.commands() if "Get-Service" not in c[-1]]
    assert "Win32_Service" in command and "Name='StonksApp'" in command
    assert "taskkill.exe /PID $p /T /F" in command
    assert "Stop-Service" not in command


def test_the_service_runner_has_no_task_to_put_back() -> None:
    runner = WindowsServiceRunner(FakeShell())
    assert not runner.has_original()
    with pytest.raises(RunnerError):
        runner.restore_original()


def test_a_refused_service_command_is_an_error() -> None:
    shell = FakeShell()
    shell.on(lambda a: True, RunResult(1, "", "access is denied"))
    with pytest.raises(RunnerError, match="access is denied"):
        WindowsServiceRunner(shell).running()


@pytest.mark.parametrize(
    ("kind", "expected"), [("task", "ScheduledTaskRunner"), ("service", "WindowsServiceRunner")]
)
def test_the_setting_picks_the_runner(tmp_path: Path, kind: str, expected: str) -> None:
    settings = DeploySettings(runner=kind)
    runner = build_runner(settings, FakeShell(), tmp_path)
    assert type(runner).__name__ == expected


def test_an_unknown_runner_or_an_unsafe_service_name_is_refused() -> None:
    with pytest.raises(ValueError):
        DeploySettings(runner="cron")
    with pytest.raises(ValueError):
        DeploySettings(service_name="x'; Stop-Computer")
