"""Which process owns a running row, and whether that process still lives.

Rows that say "running" (a tick, a data update) are closed by the process
that runs them. A process killed hard (task manager, out of memory, a
native crash) never closes them, so every writer that starts or sweeps
asks here whether the owner of such a row is gone.

An owner is ``"<host>:<pid>@<start>"``. ``<start>`` names when that
process started (the kernel boot and the start tick on Linux, the creation
time on Windows), so a later process that gets the same pid is never taken
for the owner: a container restarted with a fixed hostname hands out the
same small pids again. Owners written before the start was recorded read
as ``"<host>:<pid>"`` and fall back to the pid alone. Standard library only.
"""

from __future__ import annotations

import os
import socket
import sys


def process_alive(pid: int) -> bool:
    """Whether a process with ``pid`` runs on this host."""
    if pid <= 0:
        return False
    if sys.platform == "win32":
        import ctypes

        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _linux_start(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/stat", encoding="ascii", errors="replace") as fh:
            stat = fh.read()
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as fh:
            boot = fh.read().strip().replace("-", "")[:12]
    except OSError:
        return None
    # the command name (field 2) may hold spaces and parentheses
    fields = stat.rpartition(")")[2].split()
    if len(fields) < 20:
        return None
    return f"{boot}.{fields[19]}"  # field 22: start time in clock ticks since boot


def _windows_start(pid: int) -> str | None:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)  # pyright: ignore[reportAttributeAccessIssue]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        times = [wintypes.FILETIME() for _ in range(4)]
        if not kernel32.GetProcessTimes(handle, *(ctypes.byref(t) for t in times)):
            return None
        created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
        return f"w{created}"
    finally:
        kernel32.CloseHandle(handle)


def process_start_token(pid: int) -> str | None:
    """When the process ``pid`` on this host started, as a short string, or
    None when it does not run or the system does not say."""
    if pid <= 0:
        return None
    if sys.platform == "win32":
        return _windows_start(pid)
    if sys.platform.startswith("linux"):
        return _linux_start(pid)
    return None


#: This process's start, per pid (a forked child has its own).
_OWN_START: dict[int, str | None] = {}


def this_owner() -> str:
    """This process as an owner string: ``"<host>:<pid>@<start>"`` (without
    ``@<start>`` where the system does not say when a process started)."""
    pid = os.getpid()
    if pid not in _OWN_START:
        _OWN_START[pid] = process_start_token(pid)
    start = _OWN_START[pid]
    owner = f"{socket.gethostname()}:{pid}"
    return f"{owner}@{start}" if start else owner


def parse_owner(owner: str | None) -> tuple[str, int] | None:
    """``(host, pid)`` of an owner string, or None when it names none."""
    if not owner:
        return None
    host, sep, pid = owner.partition("@")[0].rpartition(":")
    if not sep or not host:
        return None
    try:
        return host, int(pid)
    except ValueError:
        return None


def owner_alive(owner: str | None) -> bool | None:
    """Whether the process an owner string names still runs.

    None when the owner is on another host (this host cannot tell). False
    for a malformed owner, a pid that no longer runs, or a pid that now
    belongs to a process that started at another time."""
    parsed = parse_owner(owner)
    if parsed is None or owner is None:
        return False
    host, pid = parsed
    if host != socket.gethostname():
        return None
    if not process_alive(pid):
        return False
    recorded = owner.partition("@")[2]
    if recorded:
        current = process_start_token(pid)
        if current is not None and current != recorded:
            return False
    return True
