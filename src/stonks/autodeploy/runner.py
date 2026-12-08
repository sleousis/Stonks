"""The ``AppRunner`` seam: how the app process is started and, only for an
admin's Force, stopped (REQ-OPS-CD-41, CD-55).

Every normal stop goes through the app's own drain and exit (``swap.py``);
nothing here is called to stop the app on a deploy or a restart.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

from stonks.autodeploy.system import Shell


class RunnerError(RuntimeError):
    pass


class AppRunner(ABC):
    @abstractmethod
    def start(self) -> None:
        """Start the app's launcher if it is not running."""

    @abstractmethod
    def running(self) -> bool:
        """The launcher (task or service) is running."""

    @abstractmethod
    def force_stop(self, reason: str) -> None:
        """End the app without a drain. Only an admin's Force uses it."""


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


class ScheduledTaskRunner(AppRunner):
    """The hidden per-user task ``Stonks app`` (no admin rights needed)."""

    def __init__(self, shell: Shell, task_name: str = "Stonks app") -> None:
        self.shell = shell
        self.task = task_name

    def _ps(self, command: str) -> str:
        result = self.shell.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], timeout=60
        )
        if not result.ok:
            raise RunnerError(f"task {self.task}: {result.stderr.strip()[:300]}")
        return result.stdout.strip()

    def start(self) -> None:
        if not self.running():
            self._ps(f"Start-ScheduledTask -TaskName {_ps_quote(self.task)}")

    def running(self) -> bool:
        state = self._ps(f"(Get-ScheduledTask -TaskName {_ps_quote(self.task)}).State")
        return state.strip().lower() == "running"

    def force_stop(self, reason: str) -> None:
        self._ps(f"Stop-ScheduledTask -TaskName {_ps_quote(self.task)}")
