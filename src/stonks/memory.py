"""How much memory this process uses and how much the machine has.

The job memory guard (``app/memory_guard.py``) and DuckDB's default
``memory_limit`` (``store/duck.py``) read these. Standard library only:
Windows asks ``GetProcessMemoryInfo`` and ``GlobalMemoryStatusEx``, Linux
reads ``/proc`` and the cgroup limit a container sets. Anything else, or
any failure, gives ``None`` and the caller skips its check.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

GB = 2**30


def process_private_bytes() -> int | None:
    """Bytes this process holds for itself (Windows private bytes, the
    commit charge the 2026-12-08 incident ran out of; Linux anonymous
    resident memory plus swap), or ``None``."""
    try:
        if sys.platform == "win32":
            return _windows_private()
        return _linux_private(Path("/proc/self/status"))
    except Exception:
        return None


def total_ram_bytes() -> int | None:
    """Physical memory this process may use: the machine's RAM, or a
    container's cgroup limit when that is lower. ``None`` when unknown."""
    try:
        if sys.platform == "win32":
            return _windows_total()
        return _linux_total()
    except Exception:
        return None


def _windows_private() -> int | None:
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
            ("PrivateUsage", ctypes.c_size_t),
        ]

    counters = Counters()
    counters.cb = ctypes.sizeof(Counters)
    kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    ok = psapi.GetProcessMemoryInfo(
        kernel32.GetCurrentProcess(), ctypes.byref(counters), counters.cb
    )
    return int(counters.PrivateUsage) if ok else None


def _windows_total() -> int | None:
    import ctypes
    from ctypes import wintypes

    class MemoryStatus(ctypes.Structure):
        _fields_ = [
            ("dwLength", wintypes.DWORD),
            ("dwMemoryLoad", wintypes.DWORD),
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
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
        return None
    return int(status.ullTotalPhys)


def _linux_private(path: Path) -> int | None:
    if not path.exists():
        return None
    fields: dict[str, int] = {}
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        name, _, rest = line.partition(":")
        parts = rest.split()
        if name in ("RssAnon", "VmSwap", "VmRSS") and parts:
            fields[name] = int(parts[0]) * 1024
    if "RssAnon" in fields:
        return fields["RssAnon"] + fields.get("VmSwap", 0)
    return fields.get("VmRSS")


def _linux_total() -> int | None:
    total = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE")
    for limit_file in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        path = Path(limit_file)
        if path.exists():
            text = path.read_text(encoding="ascii", errors="replace").strip()
            if text.isdigit() and 0 < int(text) < total:
                return int(text)
    return int(total) if total > 0 else None
