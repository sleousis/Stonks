"""Free system memory, for the check before a model load (CHAT-MODEL-16).

No third-party library: Windows asks ``GlobalMemoryStatusEx``, Linux reads
``/proc/meminfo`` (``MemAvailable``). Anything else, or any failure, gives
None, and the slot then skips the check instead of refusing the load.
"""

from __future__ import annotations

import sys
from pathlib import Path


def free_ram_bytes() -> int | None:
    """Bytes of physical memory free for a new process, or None."""
    try:
        if sys.platform == "win32":
            return _windows()
        return _linux(Path("/proc/meminfo"))
    except Exception:
        return None


def _windows() -> int | None:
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
    return int(status.ullAvailPhys)


def _linux(path: Path) -> int | None:
    if not path.exists():
        return None
    for line in path.read_text(encoding="ascii", errors="replace").splitlines():
        if line.startswith("MemAvailable:"):
            parts = line.split()
            return int(parts[1]) * 1024
    return None
