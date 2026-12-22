"""Ask the running server for a backup (``stonks backup backup --server URL``).

``stonks serve`` pins the lake open, and DuckDB lets one process hold a
lake file, so a backup from another process cannot copy it
(:func:`stonks.ops.backup.create_backup` raises ``in use``). The server
takes the backup instead, through its own lake connection: the same
``POST /api/backups`` job the scheduler's ``backup`` action starts. The
DuckDB copy is one ``COPY FROM DATABASE`` statement and the state DB goes
through SQLite's online backup API, so the writers keep running.

The nightly off-server backup (``deploy/backup/backup.sh``) runs this in
the api container over loopback, then restic uploads the backup folder.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field

from stonks.ops.backup import BackupError
from stonks.scheduling.api_client import SchedulerApiClient, SchedulerApiError

_TERMINAL = frozenset({"succeeded", "failed", "cancelled"})


@dataclass(frozen=True)
class ServerBackup:
    job_id: str
    backup_id: str
    pruned: list[str] = field(default_factory=list)


def request_server_backup(
    client: SchedulerApiClient,
    *,
    reason: str | None = None,
    timeout_seconds: float = 2 * 3600,
    poll_seconds: float = 2.0,
    sleep: Callable[[float], None] = time.sleep,
    monotonic: Callable[[], float] = time.monotonic,
) -> ServerBackup:
    """Start a backup job in the server and wait for it. Raises
    :class:`BackupError` when the job fails, is cancelled or outlasts
    ``timeout_seconds`` (the job keeps running in the server then)."""
    try:
        job_id = str(client.post("/api/backups", {"reason": reason} if reason else {})["id"])
        deadline = monotonic() + timeout_seconds
        while True:
            job = client.get(f"/api/jobs/{job_id}")
            status = job["status"]
            if status in _TERMINAL:
                break
            if monotonic() >= deadline:
                raise BackupError(
                    f"server backup job {job_id} still {status} after {timeout_seconds:g} s"
                )
            sleep(poll_seconds)
        if status != "succeeded":
            reason = job.get("error_detail") or job.get("error") or status
            raise BackupError(f"server backup job {job_id} {status}: {reason}")
        result = client.get(f"/api/backups/jobs/{job_id}/result")
    except SchedulerApiError as exc:
        raise BackupError(f"server backup: {exc}") from None
    return ServerBackup(
        job_id=job_id,
        backup_id=str(result["backup_id"]),
        pruned=[str(p) for p in result.get("pruned") or []],
    )
