"""Guards before a build and before a swap: free memory, free disk
(REQ-OPS-CD-12, CD-14) and the shared heavy-job lock (CD-13)."""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path

from stonks.autodeploy.contract import Blocker
from stonks.autodeploy.system import Clock, SystemProbe

GB = 1024**3


def resource_blockers(
    probe: SystemProbe,
    *,
    disk_path: Path,
    min_memory_gb: float,
    min_disk_gb: float,
    now: datetime | None = None,
) -> list[Blocker]:
    """A blocker per resource below its floor, with the figure it saw."""
    blockers: list[Blocker] = []
    free_mem = probe.free_memory_bytes() / GB
    if free_mem < min_memory_gb:
        blockers.append(
            Blocker(
                kind="memory",
                label=(
                    f"Waiting for free memory: {free_mem:.1f} GB free, needs {min_memory_gb:g} GB."
                ),
                since=now,
            )
        )
    free_disk = probe.free_disk_bytes(disk_path) / GB
    if free_disk < min_disk_gb:
        blockers.append(
            Blocker(
                kind="disk",
                label=(
                    f"Waiting for disk space: {free_disk:.1f} GB free on the release drive, "
                    f"needs {min_disk_gb:g} GB."
                ),
                since=now,
            )
        )
    return blockers


class HeavyLockTimeout(TimeoutError):
    """The heavy lock stayed taken for longer than the caller would wait."""


@contextmanager
def heavy_lock(
    path: Path,
    clock: Clock,
    *,
    stale_minutes: int = 45,
    wait_seconds: float = 3600,
    poll_seconds: float = 10,
) -> Iterator[None]:
    """The shared lock folder every heavy local job takes (pytest, e2e,
    npm build). Created with an atomic ``mkdir``; a folder older than
    ``stale_minutes`` is taken over; removed afterwards."""
    waited = 0.0
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            age = _age(path)
            if age is not None and age > timedelta(minutes=stale_minutes):
                with suppress(OSError):
                    os.rmdir(path)
                continue
            if waited >= wait_seconds:
                raise HeavyLockTimeout(f"{path} is held by another heavy job") from None
            clock.sleep(poll_seconds)
            waited += poll_seconds
    try:
        yield
    finally:
        with suppress(OSError):
            os.rmdir(path)


def _age(path: Path) -> timedelta | None:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return datetime.now(UTC) - datetime.fromtimestamp(mtime, UTC)
