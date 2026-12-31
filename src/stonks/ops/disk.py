"""Free space on a disk, for the health report (REQ-OPS-HLT-9), the
backup's own check before it starts (REQ-OPS-BAK-21) and the floor the
backfill pauses at (REQ-DATA-STORE-12, REQ-DATA-BF-15).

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


@dataclass(frozen=True)
class FloorCheck:
    """The free space of a disk against its floor. Sizes only, never a path."""

    ok: bool
    #: ``34.5 GB free of 1.9 TB (18%) on the data disk``.
    detail: str
    #: ``at least 15% and 20.0 GB free``.
    floor: str

    @property
    def problem(self) -> str | None:
        """Why the disk is too full, ``None`` while it is not."""
        return None if self.ok else f"{self.detail}; it needs {self.floor}"


def check_floor(path: str | Path, *, min_pct: float, min_gb: float, taking: int = 0) -> FloorCheck:
    """The disk holding ``path`` against both limits: the health check
    ``disk_space`` and the backfill's own guard ask the same question
    here, so they never disagree on "too full". ``taking`` asks it for the
    disk as it would be after writing that many more bytes."""
    space = disk_space(path)
    if taking > 0:
        space = DiskSpace(total=space.total, free=max(0, space.free - taking))
    floor = min_gb * GB
    return FloorCheck(
        ok=space.free_pct >= min_pct and space.free >= floor,
        detail=(
            f"{format_bytes(space.free)} free of {format_bytes(space.total)} "
            f"({int(space.free_pct)}%) on the data disk"
        ),
        floor=f"at least {min_pct:g}% and {format_bytes(floor)} free",
    )


def shortage(dest: str | Path, needed: int, name: str) -> str | None:
    """Why the disk holding ``dest`` (``name`` in the text) cannot take
    ``needed`` more bytes, ``None`` when it can."""
    free = disk_space(dest).free
    if free >= needed:
        return None
    return f"it needs about {format_bytes(needed)} and {name} has {format_bytes(free)} free"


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
