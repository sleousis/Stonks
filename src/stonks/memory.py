"""How much memory this process and its workers use and how much the machine has.

The job memory guard (``app/memory_guard.py``) and DuckDB's default
``memory_limit`` (``store/duck.py``) read these. Standard library only:
Windows asks ``GetProcessMemoryInfo`` and ``GlobalMemoryStatusEx``, Linux
reads ``/proc`` and the cgroup limit a container sets. Anything else, or
any failure, gives ``None`` and the caller skips its check.
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

GB = 2**30

#: The Windows right that reads another process's memory counters.
_QUERY_LIMITED_INFORMATION = 0x1000

#: A memory size DuckDB's ``memory_limit`` takes, like ``8GB`` or ``768MiB``.
_SIZE = re.compile(r"^\d+(\.\d+)?\s*(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)$", re.IGNORECASE)
#: What DuckDB shows for a size (``current_setting('memory_limit')``).
_SHOWN = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(bytes?|B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)\s*$", re.I)
_UNITS = {
    "b": 1,
    "byte": 1,
    "bytes": 1,
    "kb": 10**3,
    "mb": 10**6,
    "gb": 10**9,
    "tb": 10**12,
    "kib": 2**10,
    "mib": 2**20,
    "gib": 2**30,
    "tib": 2**40,
}


def is_size(text: str) -> bool:
    """True for a size like ``8GB`` or ``768MiB`` (``8G`` is refused)."""
    return bool(_SIZE.match(text.strip()))


def size_bytes(text: str) -> int | None:
    """Bytes in a size as DuckDB shows it (``"25.0 GiB"``), or ``None``."""
    found = _SHOWN.match(text)
    if not found:
        return None
    return int(float(found.group(1)) * _UNITS[found.group(2).lower()])


def process_private_bytes(pid: int | None = None) -> int | None:
    """Bytes a process holds for itself (Windows private bytes, the commit
    charge the 2026-12-08 incident ran out of; Linux anonymous resident
    memory plus swap), or ``None``. ``pid`` ``None`` is this process."""
    try:
        if sys.platform == "win32":
            return _windows_private(pid)
        return _linux_private(Path(f"/proc/{pid or 'self'}/status"))
    except Exception:
        return None


def free_ram_bytes() -> int | None:
    """Physical memory the machine can still give out, or ``None``."""
    try:
        import psutil

        return int(psutil.virtual_memory().available)
    except Exception:
        return None


def worker_private_bytes() -> int:
    """The private bytes of every worker process this one started and that
    still runs (the lab's pools, ``lab/parallel.py``). One that ends while
    it is read counts zero."""
    # imported here: a strategy in the sandbox loads this module through the
    # lake, and the sandbox refuses multiprocessing
    import multiprocessing

    children = multiprocessing.active_children()
    return sum(process_private_bytes(p.pid) or 0 for p in children if p.pid is not None)


def total_ram_bytes() -> int | None:
    """Physical memory this process may use: the machine's RAM, or a
    container's cgroup limit when that is lower. ``None`` when unknown."""
    try:
        if sys.platform == "win32":
            return _windows_total()
        return _linux_total()
    except Exception:
        return None


def _windows_private(pid: int | None) -> int | None:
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
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    if pid is None:
        handle = kernel32.GetCurrentProcess()  # not a real handle: never closed
    else:
        handle = kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
    try:
        ok = psapi.GetProcessMemoryInfo(handle, ctypes.byref(counters), counters.cb)
    finally:
        if pid is not None:
            kernel32.CloseHandle(handle)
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
