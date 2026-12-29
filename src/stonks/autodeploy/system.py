"""Seams to the machine: the clock, child processes, memory, disk, ports and
pids. Tests replace each with a fake; nothing here is called in a test."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

# Windows process flags: no console window, and below-normal priority for
# heavy build steps (REQ-OPS-CD-13).
CREATE_NO_WINDOW = 0x08000000
BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
CREATE_NEW_PROCESS_GROUP = 0x00000200

#: Once a command's time is up and its processes are ended, its last output
#: is waited for this long and no longer.
LAST_OUTPUT_SECONDS = 10.0

#: Every command gets these, unless they are set already. git gives up on a
#: transfer that sends nothing for 30 s (GitHub sends a keepalive every few
#: seconds while it works), and never asks a question nobody can see.
_UNATTENDED = {
    "GIT_HTTP_LOW_SPEED_LIMIT": "1",
    "GIT_HTTP_LOW_SPEED_TIME": "30",
    "GIT_TERMINAL_PROMPT": "0",
}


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


def _unattended(env: dict[str, str] | None) -> dict[str, str]:
    return {**_UNATTENDED, **(os.environ if env is None else env)}


def _flags(low_priority: bool) -> int:
    if sys.platform != "win32":
        return 0
    flags = CREATE_NO_WINDOW
    if low_priority:
        flags |= BELOW_NORMAL_PRIORITY_CLASS
    return flags


def _end_pids(pids: set[int]) -> None:
    """End these processes and all they started. Never raises: the caller
    is already dealing with something that went wrong."""
    if not pids:
        return
    if sys.platform == "win32":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(
                ["taskkill", "/T", "/F", *(a for pid in pids for a in ("/PID", str(pid)))],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                creationflags=_flags(False),
                check=False,
                timeout=60,
            )
        return
    for pid in pids:  # pragma: no cover - Linux CI
        with contextlib.suppress(OSError):
            os.kill(pid, signal.SIGKILL)


def _family(pid: int) -> set[int]:
    """``pid`` and every process it started, also once it exited itself."""
    if sys.platform == "win32":
        with contextlib.suppress(Exception):  # the snapshot is a help, not a need
            return _process_tree({pid}, RealSystemProbe().process_started)
    return {pid}  # pragma: no cover - Linux CI


def end_tree(proc: subprocess.Popen) -> None:
    """End a child and every process it started. ``git``, ``npm.cmd`` and
    ``stonks.exe`` are launchers: the program that does the work is their
    child, and it lives on when only the launcher is stopped (finding 14).
    A launcher that has already gone is no obstacle. A program whose whole
    line of parents has gone is not found, so callers never wait for the
    tree without a limit."""
    if sys.platform == "win32":
        # ``proc`` holds the process open, so its pid is not given away.
        _end_pids(_family(proc.pid))
    else:  # pragma: no cover - Linux CI
        with contextlib.suppress(OSError):
            os.killpg(proc.pid, signal.SIGKILL)
    if proc.poll() is None:
        with contextlib.suppress(OSError):
            proc.kill()


def end_children() -> None:
    """End every process this one started."""
    me = os.getpid()
    if sys.platform == "win32":
        _end_pids(_family(me) - {me})
        return
    done = subprocess.run(  # pragma: no cover - Linux CI
        ["ps", "-o", "pid=", "--ppid", str(me)],
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    _end_pids({int(p) for p in done.stdout.split()})  # pragma: no cover - Linux CI


class _Popen:
    def __init__(self, proc: subprocess.Popen, log_handle) -> None:
        self._proc = proc
        self._log = log_handle

    def poll(self) -> int | None:
        return self._proc.poll()

    def terminate(self) -> None:
        """Stop the child and every process it started."""
        if self._proc.poll() is not None:
            return
        end_tree(self._proc)

    def wait(self, timeout: float) -> int | None:
        try:
            return self._proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return None
        finally:
            if self._proc.poll() is not None and self._log is not None:
                self._log.close()


class SubprocessShell:
    """The real shell: every child hidden, output captured. ``timeout``
    holds for the whole process tree: ``subprocess.run`` stops only the
    direct child and then waits, without a limit, for its children to close
    the output they share."""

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
            proc = subprocess.Popen(
                args,
                cwd=cwd,
                env=_unattended(env),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=_flags(low_priority),
                start_new_session=sys.platform != "win32",
            )
        except OSError as exc:
            return RunResult(127, "", str(exc))
        try:
            out, err = proc.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            end_tree(proc)
            try:
                out, _ = proc.communicate(timeout=LAST_OUTPUT_SECONDS)
            except subprocess.TimeoutExpired:
                out = ""  # something still holds the pipe: leave it
            return RunResult(124, out or "", f"timed out after {timeout} s")
        except BaseException:
            end_tree(proc)
            raise
        return RunResult(proc.returncode, out or "", err or "")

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
            env=_unattended(env),
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            creationflags=_flags(False),
            start_new_session=sys.platform != "win32",
        )
        return _Popen(proc, handle if log is not None else None)


class SystemProbe(Protocol):
    def free_memory_bytes(self) -> int: ...

    def app_memory_bytes(self, host: str, port: int) -> int:
        """The working set of the process listening on ``port`` and its
        children: what comes back when the app exits. ``0`` when nothing
        listens there or it cannot be read."""
        ...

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

    def app_memory_bytes(self, host: str, port: int) -> int:
        # Standard library only (design section 13), so ctypes on Windows.
        if sys.platform != "win32":  # pragma: no cover - the deployer runs on Windows
            return 0
        try:
            pids = _listening_pids(port)
            if not pids:
                return 0
            family = _process_tree(pids, self.process_started)
            return sum(_working_set(pid) for pid in family)
        except Exception:  # a probe never stops the deployer (P49)
            return 0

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


# ---- Windows helpers for app_memory_bytes ------------------------------------------


def _listening_pids(port: int) -> set[int]:  # pragma: no cover - Windows only
    """Pids with a TCP socket listening on ``port`` (IPv4 and IPv6)."""
    import ctypes
    from ctypes import wintypes

    iphlpapi = ctypes.windll.iphlpapi  # type: ignore[attr-defined]
    listener_table = 3  # TCP_TABLE_OWNER_PID_LISTENER
    pids: set[int] = set()
    # AF_INET rows are 6 DWORDs, AF_INET6 rows are 16 + 4 + 16 + 4 + 4 + 4 + 4 + 4 bytes.
    for family, row_size, port_at, pid_at in ((2, 24, 8, 20), (23, 56, 20, 52)):
        size = wintypes.DWORD(0)
        iphlpapi.GetExtendedTcpTable(None, ctypes.byref(size), False, family, listener_table, 0)
        if not size.value:
            continue
        buf = ctypes.create_string_buffer(size.value + 4096)
        size = wintypes.DWORD(len(buf))
        if iphlpapi.GetExtendedTcpTable(buf, ctypes.byref(size), False, family, listener_table, 0):
            continue
        raw = buf.raw
        count = int.from_bytes(raw[0:4], "little")
        for i in range(count):
            row = 4 + i * row_size
            local = int.from_bytes(raw[row + port_at : row + port_at + 4], "little") & 0xFFFF
            if socket.ntohs(local) == port:
                pids.add(int.from_bytes(raw[row + pid_at : row + pid_at + 4], "little"))
    pids.discard(0)
    return pids


def _process_tree(
    roots: set[int], started: Callable[[int], float | None]
) -> set[int]:  # pragma: no cover - Windows only
    """``roots`` and every process they started. A child must have started
    after its parent, so a reused parent pid adds nothing."""
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snap = kernel32.CreateToolhelp32Snapshot(2, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return set(roots)
    children: dict[int, list[int]] = {}
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            children.setdefault(int(entry.th32ParentProcessID), []).append(int(entry.th32ProcessID))
            ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snap)
    family = set(roots)
    todo = list(roots)
    while todo:
        parent = todo.pop()
        parent_start = started(parent)
        for child in children.get(parent, []):
            if child in family or child == parent:
                continue
            child_start = started(child)
            if parent_start is not None and child_start is not None and child_start < parent_start:
                continue
            family.add(child)
            todo.append(child)
    return family


def _working_set(pid: int) -> int:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    class Counters(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return 0
    try:
        counters = Counters()
        counters.cb = ctypes.sizeof(Counters)
        if not kernel32.K32GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb):
            return 0
        return int(counters.WorkingSetSize)
    finally:
        kernel32.CloseHandle(handle)
