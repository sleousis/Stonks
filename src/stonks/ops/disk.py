"""Free space on a disk, for the health report (REQ-OPS-HLT-9) and the
backup's own check before it starts (REQ-OPS-BAK-21).

:func:`disk_space` is the one place that asks the operating system, so
tests swap it for a fixed answer instead of depending on the machine
they run on. Call it through the module (``disk.disk_space(...)``).
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path

#: Sizes are shown in decimal units, the way disks are sold and the way
#: Windows Explorer and ``df -H`` count them.
_UNITS = (("TB", 10**12), ("GB", 10**9), ("MB", 10**6), ("KB", 10**3))

GB = 10**9


@dataclass(frozen=True)
class DiskSpace:
    total: int
    free: int

    @property
    def free_pct(self) -> float:
        return 100.0 * self.free / self.total if self.total > 0 else 0.0


def existing_ancestor(path: str | Path) -> Path:
    """``path`` or its nearest folder that exists (a backup folder may not
    exist yet, but the disk it will live on does)."""
    current = Path(path).absolute()
    while not current.exists() and current.parent != current:
        current = current.parent
    return current


def measure(path: str | Path) -> DiskSpace:
    """Total and free bytes of the disk holding ``path``."""
    usage = shutil.disk_usage(existing_ancestor(path))
    return DiskSpace(total=int(usage.total), free=int(usage.free))


#: The seam: what every caller uses, and what tests replace.
disk_space = measure


def same_disk(a: str | Path, b: str | Path) -> bool:
    """Whether two paths sit on the same file system (a hard link works)."""
    try:
        return os.stat(existing_ancestor(a)).st_dev == os.stat(existing_ancestor(b)).st_dev
    except OSError:
        return False


def format_bytes(size: float) -> str:
    """``12.3 GB``, ``850.0 MB``, ``512 bytes``."""
    for unit, scale in _UNITS:
        if abs(size) >= scale:
            return f"{size / scale:.1f} {unit}"
    return f"{int(size)} bytes"
