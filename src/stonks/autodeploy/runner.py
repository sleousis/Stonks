"""The ``AppRunner`` seam: how the app process is started and, only for an
admin's Force, stopped (REQ-OPS-CD-41, CD-55).

Every normal stop goes through the app's own drain and exit (``swap.py``);
nothing here is called to stop the app on a deploy or a restart.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from stonks.autodeploy.contract import RETIRED_NATIVE_FILE, LauncherStatus
from stonks.autodeploy.system import Shell


class RunnerError(RuntimeError):
    pass


class AppRunner(ABC):
    #: ``True``: a drained app leaves through ``/api/ops/drain/exit`` and its
    #: launcher starts the release the pointer names (code 75). ``False``
    #: (Compose): the deployer stops the drained app itself with
    #: :meth:`stop_drained` and never asks it to exit, since a restart policy
    #: would start the old image again (containers plan section 6).
    exits_by_itself: bool = True

    def stop_drained(self) -> None:
        """Stop an app that already reported ``drained``. Only runners with
        ``exits_by_itself = False`` have one."""
        raise RunnerError("this runner stops the app through its own exit")

    def hold_down(self, reason: str) -> None:
        """Keep a crashing release down after a migration (failed-down). The
        task launcher obeys ``control/stop`` by itself; nothing to do."""
        _ = reason  # the task launcher needs no call

    def live_status(self) -> LauncherStatus | None:
        """The app's start state when the runner knows it better than
        ``control/launcher.json``; ``None``: read the file."""
        return None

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

    def __init__(
        self, shell: Shell, task_name: str = "Stonks app", home: Path | None = None
    ) -> None:
        self.shell = shell
        self.task = task_name
        self.home = home

    def _ps(self, command: str) -> str:
        result = self.shell.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command], timeout=60
        )
        if not result.ok:
            raise RunnerError(f"task {self.task}: {result.stderr.strip()[:300]}")
        return result.stdout.strip()

    def retired(self) -> bool:
        return self.home is not None and (self.home / RETIRED_NATIVE_FILE).exists()

    def start(self) -> None:
        if self.retired():
            # The app moved to Compose: the native app never comes back
            # beside it (containers plan fix 1).
            raise RunnerError(f"{RETIRED_NATIVE_FILE} is set: the native app stays retired")
        if not self.running():
            self._ps(f"Start-ScheduledTask -TaskName {_ps_quote(self.task)}")

    def running(self) -> bool:
        state = self._ps(f"(Get-ScheduledTask -TaskName {_ps_quote(self.task)}).State")
        return state.strip().lower() == "running"

    def force_stop(self, reason: str) -> None:
        self._ps(f"Stop-ScheduledTask -TaskName {_ps_quote(self.task)}")
