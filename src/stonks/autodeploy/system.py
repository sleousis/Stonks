"""Seams to the machine: the clock, child processes, memory, disk, ports and
pids. Tests replace each with a fake; nothing here is called in a test."""

from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

# Windows process flags: no console window, and below-normal priority for
# heavy build steps (REQ-OPS-CD-13).
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_NEW_PROCESS_GROUP = 0x00000200


class Clock(Protocol):
    def now(self) -> datetime: ...

    def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def sleep(self, seconds: float) -> None:
        time.sleep(max(0.0, seconds))


@dataclass
class RunResult:
    code: int
    stdout: str = ""
    stderr: str = ""

    @property
    def ok(self) -> bool:
        return self.code == 0


class ProcessHandle(Protocol):
    def poll(self) -> int | None: ...

    def terminate(self) -> None: ...

    def wait(self, timeout: float) -> int | None: ...


class Shell(Protocol):
    """Runs a program hidden and waits for it."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        low_priority: bool = False,
    ) -> RunResult: ...

    def spawn(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        log: Path | None = None,
    ) -> ProcessHandle: ...


def _flags(low_priority: bool) -> int:
    if sys.platform != "win32":
        return 0
    flags = CREATE_NO_WINDOW
    if low_priority:
        flags |= BELOW_NORMAL_PRIORITY_CLASS
    return flags


class _Popen:
    def __init__(self, proc: subprocess.Popen, log_handle) -> None:
        self._proc = proc
        self._log = log_handle

    def poll(self) -> int | None:
        return self._proc.poll()

    def terminate(self) -> None:
        """Stop the child and every process it started: ``stonks.exe`` is a
        launcher that runs python as its own child (finding 14)."""
        if self._proc.poll() is not None:
            return
        if sys.platform == "win32":
            subprocess.run(
                ["taskkill", "/T", "/F", "/PID", str(self._proc.pid)],
                capture_output=True,
                creationflags=_flags(False),
                check=False,
                timeout=60,
            )
        else:  # pragma: no cover - Linux CI
            self._proc.terminate()

    def wait(self, timeout: float) -> int | None:
        try:
            return self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        finally:
            if self._proc.poll() is not None and self._log is not None:
                self._log.close()


class SubprocessShell:
    """The real shell: every child hidden, output captured."""

    def run(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        timeout: float | None = None,
        low_priority: bool = False,
    ) -> RunResult:
        try:
            done = subprocess.run(
                args,
                cwd=cwd,
                env=env,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                creationflags=_flags(low_priority),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            return RunResult(124, str(exc.stdout or ""), f"timed out after {timeout} s")
        except OSError as exc:
            return RunResult(127, "", str(exc))
        return RunResult(done.returncode, done.stdout or "", done.stderr or "")

    def spawn(
        self,
        args: list[str],
        *,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
        log: Path | None = None,
    ) -> ProcessHandle:
        handle = log.open("a", encoding="utf-8") if log is not None else subprocess.DEVNULL
        proc = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=_flags(False),
        )
        return _Popen(proc, handle if log is not None else None)


class SystemProbe(Protocol):
    def free_memory_bytes(self) -> int: ...

    def free_disk_bytes(self, path: Path) -> int: ...

    def port_in_use(self, host: str, port: int) -> bool: ...

    def pid_alive(self, pid: int) -> bool: ...

    def process_started(self, pid: int) -> float | None:
        """When ``pid`` started (seconds since the epoch), ``None`` when
        unknown: with the pid it tells a reused pid apart (finding 11)."""
        ...


class RealSystemProbe:
    def free_memory_bytes(self) -> int:
        if sys.platform == "win32":
            import ctypes

            class MemoryStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            status = MemoryStatus()
            status.dwLength = ctypes.sizeof(MemoryStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))  # type: ignore[attr-defined]
            return int(status.ullAvailPhys)
        try:  # pragma: no cover - Linux CI
            with open("/proc/meminfo", encoding="ascii") as handle:
                for line in handle:
                    if line.startswith("MemAvailable:"):
                        return int(line.split()[1]) * 1024
        except OSError:
            pass
        return 0  # pragma: no cover

    def free_disk_bytes(self, path: Path) -> int:
        probe = path
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        return shutil.disk_usage(probe).free

    def port_in_use(self, host: str, port: int) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.0)
            return sock.connect_ex((host, port)) == 0

    def pid_alive(self, pid: int) -> bool:
        if pid <= 0:
            return False
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
            if not handle:
                return False
            try:
                code = ctypes.c_ulong()
                kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
                return code.value == 259  # STILL_ACTIVE
            finally:
                kernel32.CloseHandle(handle)
        try:  # pragma: no cover - Linux CI
            os.kill(pid, 0)
        except OSError:
            return False
        return True  # pragma: no cover

    def process_started(self, pid: int) -> float | None:
        if pid <= 0:
            return None
        if sys.platform == "win32":
            import ctypes

            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(0x1000, False, pid)
            if not handle:
                return None
            try:
                times = [ctypes.c_ulonglong() for _ in range(4)]
                if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
                    return None
                # FILETIME: 100 ns since 1601-01-01.
                return times[0].value / 1e7 - 11644473600.0
            finally:
                kernel32.CloseHandle(handle)
        try:  # pragma: no cover - Linux CI
            return os.stat(f"/proc/{pid}").st_mtime
        except OSError:
            return None


@dataclass
class Machine:
    """Everything the deployer needs from the machine, in one place."""

    clock: Clock = field(default_factory=SystemClock)
    shell: Shell = field(default_factory=SubprocessShell)
    probe: SystemProbe = field(default_factory=RealSystemProbe)
