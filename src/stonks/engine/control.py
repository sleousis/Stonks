"""Start and stop the engine process from outside (roadmap 21.2.5).

The engine is one always-on process per install. It is controlled through
files in its control directory (``[engine] control_dir``, default
``engine`` next to the state DB), so every scheduler backend and the
operator talk to it the same way:

- ``engine.lock``: the running process holds an OS file lock on it
  (``store.filelock``). The OS drops the lock when the process dies, so a
  crash never leaves a stale "running" flag. Nothing else is needed to
  know whether the engine is up.
- ``stop``: a stop request. The process checks it on every event (sources
  send heartbeats while idle) and stops cleanly. The file names who asked
  and why (JSON), for the run row and the log.
- ``start``: who asked for the next start and why (JSON). The process
  reads and removes it when it starts, for the engine history.
- ``engine.log``: the output of a process the scheduler started.

:class:`EngineLauncher` is the seam that starts an engine. While the app
runs, ``stonks.app.engine_host`` takes over (:func:`use_launcher`) and runs
it on a thread of the app. Without it
:class:`SubprocessLauncher` runs ``python -m stonks.engine run`` detached
from the scheduler, so a scheduler restart does not stop the engine.
Tests pass a fake launcher.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from stonks.logging import get_logger
from stonks.store.filelock import FileLock

_log = get_logger("stonks.engine.control")

LOCK_NAME = "engine.lock"
STOP_NAME = "stop"
START_NAME = "start"
LOG_NAME = "engine.log"

#: ``subprocess`` defines these on Windows only.
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000

#: How long a start waits for the lock. A status read probes it for an
#: instant (:meth:`EngineControl.running`), and that must not fail a start.
LOCK_WAIT_SECONDS = 1.0


@dataclass(frozen=True)
class ControlRequest:
    """Who asked for a start or a stop, and why (REQ-ADV-IMON-12)."""

    actor: str
    reason: str


def _write_request(path: Path, actor: str, reason: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"actor": actor, "reason": reason}), encoding="utf-8")


def _read_request(path: Path, default_actor: str) -> ControlRequest | None:
    """The request in ``path``. Plain text (an older stop file) is a reason."""
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    if isinstance(data, dict):
        actor = str(data.get("actor") or "").strip() or default_actor
        return ControlRequest(actor=actor, reason=str(data.get("reason") or "").strip())
    return ControlRequest(actor=default_actor, reason=raw.strip())


class EngineAlreadyRunningError(RuntimeError):
    """Another engine process holds the lock."""


class EngineControl:
    """The control directory. See the module doc."""

    def __init__(self, directory: str | Path) -> None:
        self.dir = Path(directory)

    @property
    def lock_path(self) -> Path:
        return self.dir / LOCK_NAME

    @property
    def stop_path(self) -> Path:
        return self.dir / STOP_NAME

    @property
    def start_path(self) -> Path:
        return self.dir / START_NAME

    @property
    def log_path(self) -> Path:
        return self.dir / LOG_NAME

    # ---- the process side ----------------------------------------------------------

    def acquire(self) -> FileLock:
        """Take the engine lock for this process. Raises
        :class:`EngineAlreadyRunningError` when another process holds it.
        Clears an old stop request, so a new start is not stopped at once."""
        lock = FileLock(self.lock_path, timeout=LOCK_WAIT_SECONDS)
        try:
            lock.acquire()
        except TimeoutError:
            raise EngineAlreadyRunningError(
                f"another engine process holds {self.lock_path}"
            ) from None
        self.clear_stop()
        return lock

    def stop_requested(self) -> bool:
        return self.stop_path.exists()

    def clear_stop(self) -> None:
        self.stop_path.unlink(missing_ok=True)

    def stop_request(self) -> ControlRequest | None:
        """Who asked to stop, and why (``None``: no stop request)."""
        return _read_request(self.stop_path, "unknown")

    def take_start_request(self) -> ControlRequest | None:
        """Who asked for this start, and why. Removes the request."""
        request = _read_request(self.start_path, "unknown")
        self.start_path.unlink(missing_ok=True)
        return request

    # ---- the operator side ---------------------------------------------------------

    def running(self) -> bool:
        """Whether an engine process holds the lock now."""
        if not self.lock_path.exists():
            return False
        probe = FileLock(self.lock_path, timeout=0.0)
        try:
            probe.acquire()
        except TimeoutError:
            return True
        probe.release()
        return False

    def request_stop(self, reason: str = "requested", *, actor: str = "unknown") -> None:
        _write_request(self.stop_path, actor, reason)

    def request_start(self, reason: str, *, actor: str) -> None:
        """Leave who asks for the next start and why, for the process to
        record. Write it just before launching."""
        _write_request(self.start_path, actor, reason)

    def wait_stopped(
        self,
        timeout: float,
        *,
        poll: float = 0.25,
        sleep: Callable[[float], object] = time.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> bool:
        """Wait up to ``timeout`` seconds for the process to exit."""
        deadline = monotonic() + timeout
        while self.running():
            if monotonic() >= deadline:
                return False
            sleep(poll)
        return True


@dataclass(frozen=True)
class LaunchResult:
    pid: int | None
    command: tuple[str, ...]


class EngineLauncher(ABC):
    """Starts an engine process for a session."""

    @abstractmethod
    def launch(self, control: EngineControl, session: date) -> LaunchResult: ...


class _Current:
    launcher: EngineLauncher | None = None


def use_launcher(launcher: EngineLauncher | None, *, only: EngineLauncher | None = None) -> None:
    """Start this process's engines with ``launcher`` from now on. ``None``
    goes back to a process of its own. ``only`` changes it just while that
    launcher is the one in use."""
    if only is None or _Current.launcher is only:
        _Current.launcher = launcher


def current_launcher() -> EngineLauncher:
    return _Current.launcher or SubprocessLauncher()


def engine_command(session: date, *, python: str | None = None) -> list[str]:
    return [
        python or sys.executable,
        "-m",
        "stonks.engine",
        "run",
        "--session",
        session.isoformat(),
    ]


def background_flags(platform: str = sys.platform) -> dict[str, object]:
    """Popen options that detach the engine from its starter and show no
    window (REQ-ADV-PROC-5). On Windows that is ``CREATE_NO_WINDOW``, never
    ``DETACHED_PROCESS``: a virtual environment's ``python.exe`` starts the
    real interpreter as a child, and a child of a process with no console
    opens a visible one. With ``CREATE_NO_WINDOW`` it inherits the hidden
    console."""
    if platform == "win32":
        return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}
    return {"start_new_session": True}


class SubprocessLauncher(EngineLauncher):
    """``python -m stonks.engine run`` in its own process group with no
    window, output to ``engine.log``. The environment (``STONKS_CONFIG`` and the secrets) is
    passed on as is."""

    def __init__(
        self,
        *,
        python: str | None = None,
        popen: Callable[..., subprocess.Popen[bytes]] = subprocess.Popen,
        extra_args: Sequence[str] = (),
    ) -> None:
        self.python = python
        self._popen = popen
        self.extra_args = tuple(extra_args)

    def launch(self, control: EngineControl, session: date) -> LaunchResult:
        control.dir.mkdir(parents=True, exist_ok=True)
        command = [*engine_command(session, python=self.python), *self.extra_args]
        with open(control.log_path, "ab") as log:
            proc = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                close_fds=True,
                **background_flags(),  # type: ignore[arg-type]
            )
        _log.info("engine.launched", pid=proc.pid, session=session.isoformat())
        return LaunchResult(pid=proc.pid, command=tuple(command))
