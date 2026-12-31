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
from stonks.core.clock import SYSTEM_CLOCK

GB = 1024**3


def resource_blockers(
    probe: SystemProbe,
    *,
    disk_path: Path,
    min_memory_gb: float,
    min_disk_gb: float,
    now: datetime | None = None,
    app_host: str = "127.0.0.1",
    app_port: int | None = None,
    margin_gb: float = 0.0,
    build_gb: float | None = None,
    floor_gb: float = 0.0,
) -> list[Blocker]:
    """A blocker per resource below its floor, with the figures it saw.

    ``min_memory_gb`` is what the new release needs once the old one has
    exited. The old app's working set (the process serving ``app_port``)
    comes back at that point, so it counts, less ``margin_gb``. Without
    this a busy app, whose DuckDB cache holds most of the RAM, keeps the
    gate shut until something else restarts it.

    ``build_gb`` is set before a build, which runs beside the old app: then
    the memory free right now must cover the build's own share plus
    ``floor_gb``, so the machine keeps that much free while it builds.
    """
    blockers: list[Blocker] = []
    free_mem = probe.free_memory_bytes() / GB
    app_mem = probe.app_memory_bytes(app_host, app_port) / GB if app_port else 0.0
    reclaim = max(0.0, app_mem - margin_gb) if app_mem > 0 else 0.0
    usable = free_mem + reclaim
    if usable < min_memory_gb:
        if app_mem > 0:
            label = (
                f"Waiting for free memory: {free_mem:.1f} GB free plus {app_mem:.1f} GB the"
                f" running app frees on restart, less a {margin_gb:g} GB margin, is"
                f" {usable:.1f} GB, needs {min_memory_gb:g} GB."
            )
        else:
            label = f"Waiting for free memory: {free_mem:.1f} GB free, needs {min_memory_gb:g} GB."
        blockers.append(Blocker(kind="memory", label=label, since=now))
    elif build_gb is not None and free_mem < build_gb + floor_gb:
        blockers.append(
            Blocker(
                kind="memory",
                label=(
                    f"Waiting for free memory to build: {free_mem:.1f} GB free, the build needs"
                    f" about {build_gb:g} GB and {floor_gb:g} GB must stay free."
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
    npm build). Created with an atomic ``mkdir``; a lock older than
    ``stale_minutes`` is taken over; removed afterwards. Some tools leave
    the lock as a plain file (2026-12-15): a stale file is taken over the
    same way, a fresh one is waited for like a folder."""
    waited = 0.0
    while True:
        try:
            os.mkdir(path)
            break
        except FileExistsError:
            age = _age(path)
            if age is not None and age > timedelta(minutes=stale_minutes) and _take_over(path):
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


def _take_over(path: Path) -> bool:
    """Remove a stale lock, folder or file. ``False`` when it cannot be
    removed (a folder with files in it, no rights): then it is waited for."""
    try:
        if path.is_dir():
            os.rmdir(path)
        else:
            os.remove(path)
    except FileNotFoundError:
        return True  # another waiter took it over first
    except OSError:
        return False
    return True


def _age(path: Path) -> timedelta | None:
    try:
        mtime = path.stat().st_mtime
    except OSError:
        return None
    return SYSTEM_CLOCK.now() - datetime.fromtimestamp(mtime, UTC)
