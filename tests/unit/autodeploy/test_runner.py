"""The scheduled task runner puts the dev checkout's own task back
(REQ-OPS-CD-36). No test calls the Task Scheduler."""

from __future__ import annotations

from pathlib import Path

import pytest

from stonks.autodeploy.runner import RunnerError, ScheduledTaskRunner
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
