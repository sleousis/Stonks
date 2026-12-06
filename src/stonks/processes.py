"""Which process owns a running row, and whether that process still lives.

Rows that say "running" (a tick, a data update) are closed by the process
that runs them. A process killed hard (task manager, out of memory, a
native crash) never closes them, so every writer that starts or sweeps
asks here whether the owner of such a row is gone.

An owner is ``"<host>:<pid>"``. Standard library only.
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


def this_owner() -> str:
    """This process as an owner string: ``"<host>:<pid>"``."""
    return f"{socket.gethostname()}:{os.getpid()}"


def parse_owner(owner: str | None) -> tuple[str, int] | None:
    """``(host, pid)`` of an owner string, or None when it names none."""
    if not owner:
        return None
    host, sep, pid = owner.rpartition(":")
    if not sep or not host:
        return None
    try:
        return host, int(pid)
    except ValueError:
        return None
