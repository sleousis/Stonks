"""Free system and GPU memory, for the check before a model load
(CHAT-MODEL-16).

No third-party library: Windows asks ``GlobalMemoryStatusEx``, Linux reads
``/proc/meminfo`` (``MemAvailable``). Free GPU memory comes from
``nvidia-smi``, run with no window. Anything else, or any failure, gives
None, and the slot then skips that part of the check instead of refusing
the load.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Literal

from stonks.platform_monitor.hidden import run_hidden

_MB = 1024**2
#: The longest the GPU reading may take before it counts as unknown.
_GPU_TIMEOUT_SECONDS = 3.0

type Runner = Callable[[list[str], float], subprocess.CompletedProcess[str]]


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


def free_gpu_bytes(
    *, exe: str | Literal["auto"] | None = "auto", run: Runner = run_hidden
) -> int | None:
    """Bytes of GPU memory free now on every NVIDIA card together, or None
    when there is no card, no driver or the reading failed."""
    program = shutil.which("nvidia-smi") if exe == "auto" else exe
    if not program:
        return None
    try:
        done = run(
            [program, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
            _GPU_TIMEOUT_SECONDS,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    return parse_gpu_free(done.stdout)


def parse_gpu_free(output: str) -> int | None:
    """The sum of ``nvidia-smi`` free memory lines (MiB), in bytes, or None
    when no line is a number."""
    total = 0.0
    found = False
    for line in output.splitlines():
        try:
            total += float(line.strip())
        except ValueError:
            continue
        found = True
    return int(total * _MB) if found else None
