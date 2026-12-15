"""The ``AppRunner`` seam: how the app process is started and, only for an
admin's Force, stopped (REQ-OPS-CD-41, CD-55).

Every normal stop goes through the app's own drain and exit (``swap.py``);
nothing here is called to stop the app on a deploy or a restart.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
from typing import TYPE_CHECKING

from stonks.autodeploy.system import Shell

if TYPE_CHECKING:
    from stonks.autodeploy.settings import DeploySettings

#: The app task as it was before ``install.ps1 -RepointAppTask`` changed it.
SAVED_TASK_FILE = "app-task-original.xml"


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

    def has_original(self) -> bool:
        """What started the app before the cutover was saved (CD-36)."""
        return False

    def restore_original(self) -> None:
        """Put back what started the app before the cutover, without
        starting it. Only call it once the app's process has ended."""
        raise RunnerError("no saved task to go back to")


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


class _PowerShellRunner(AppRunner):
    """Runs one hidden PowerShell command per call."""

    shell: Shell
    target: str

    def _ps(self, command: str) -> str:
        result = self.shell.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], timeout=60
        )
        if not result.ok:
            raise RunnerError(f"{self.target}: {result.stderr.strip()[:300]}")
        return result.stdout.strip()


class ScheduledTaskRunner(_PowerShellRunner):
    """The hidden per-user task ``Stonks app`` (no admin rights needed)."""

    def __init__(
        self, shell: Shell, task_name: str = "Stonks app", *, saved_task: Path | None = None
    ) -> None:
        self.shell = shell
        self.task = task_name
        self.target = f"task {task_name}"
        self.saved_task = saved_task

    def start(self) -> None:
        if not self.running():
            self._ps(f"Start-ScheduledTask -TaskName {_ps_quote(self.task)}")

    def running(self) -> bool:
        state = self._ps(f"(Get-ScheduledTask -TaskName {_ps_quote(self.task)}).State")
        return state.strip().lower() == "running"

    def force_stop(self, reason: str) -> None:
        self._ps(f"Stop-ScheduledTask -TaskName {_ps_quote(self.task)}")

    def has_original(self) -> bool:
        return self.saved_task is not None and self.saved_task.is_file()

    def restore_original(self) -> None:
        if self.saved_task is None or not self.has_original():
            raise RunnerError("no saved task to go back to")
        # The launcher loop is idle here (the app exited). It has to end, or
        # the task would count as running and not start its old action.
        self._ps(f"Stop-ScheduledTask -TaskName {_ps_quote(self.task)}")
        self._ps(
            "$ErrorActionPreference = 'Stop'; "
            f"Register-ScheduledTask -TaskName {_ps_quote(self.task)}"
            f" -Xml (Get-Content -Raw -LiteralPath {_ps_quote(str(self.saved_task))})"
            " -Force | Out-Null"
        )


class WindowsServiceRunner(_PowerShellRunner):
    """The WinSW Windows service of REQ-OPS-DEP-26 (``deploy/pc/winsw``).

    A normal stop of the service runs ``stop-app.ps1``, the app's drain; the
    deployer never uses it. Force ends the service's process tree instead,
    and Windows starts the service again through its failure actions. The
    account the deployer runs as needs the right to start the service and
    to end its process: the service runs as the owner's own account."""

    def __init__(self, shell: Shell, service_name: str = "StonksApp") -> None:
        self.shell = shell
        self.service = service_name
        self.target = f"service {service_name}"

    def start(self) -> None:
        if not self.running():
            self._ps(f"Start-Service -Name {_ps_quote(self.service)}")

    def running(self) -> bool:
        state = self._ps(f"(Get-Service -Name {_ps_quote(self.service)}).Status")
        return state.strip().lower() == "running"

    def force_stop(self, reason: str) -> None:
        # ``service_name`` holds only letters, digits, ``.``, ``_`` and ``-``.
        self._ps(
            f"$p = (Get-CimInstance Win32_Service -Filter \"Name='{self.service}'\").ProcessId; "
            "if ($p) { taskkill.exe /PID $p /T /F | Out-Null }"
        )


def build_runner(settings: DeploySettings, shell: Shell, home: Path) -> AppRunner:
    """The runner ``[deploy] runner`` names (CD-41)."""
    if settings.runner == "service":
        return WindowsServiceRunner(shell, settings.service_name)
    return ScheduledTaskRunner(shell, settings.task_name, saved_task=home / SAVED_TASK_FILE)
