"""What the deployer tries again later, kept in the deploy home so that it
survives a restart of the deployer.

**A failed backup** (REQ-OPS-CD-18). A backup that fails, fails for the next
merge too: the app that takes it and the data are the same. On 2026-12-14
three merges drained the app for an hour each for the same backup. So after a
failure no update drains the app for 1, 2, 4 ... at most 12 hours, whatever is
merged meanwhile. Deploy now does not wait.

**The previous release after a rollback that failed too** (REQ-OPS-CD-21).

The new release failed its gate and applied no migration, and then the
previous release failed its gate as well. The launcher restarts whatever
``current.json`` names, but it cannot see an app that hangs, and it cannot
move the pointers. So the deployer runs the rollback again by itself, after
5, 10, 20 ... at most 60 minutes, until the previous release passes its gate
or another release is installed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from stonks.autodeploy.contract import CommitRef, ReleasePointer
from stonks.autodeploy.files import read_model, write_json

RETRY_FILE = "rollback_retry.json"
BACKUP_RETRY_FILE = "backup_retry.json"


class RollbackRetry(BaseModel):
    """The rollback still to finish."""

    model_config = ConfigDict(extra="ignore")

    deploy_id: str
    failed: ReleasePointer
    previous: ReleasePointer
    #: The commit that failed, as its notices name it.
    ref: CommitRef
    reason: str
    #: Tries made by the deployer after the first rollback.
    attempts: int = 0
    next_at: datetime


class RetryStore:
    def __init__(self, home: Path) -> None:
        self.path = home / RETRY_FILE

    def get(self) -> RollbackRetry | None:
        return read_model(self.path, RollbackRetry)

    def save(self, retry: RollbackRetry) -> None:
        write_json(self.path, retry)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


class BackupRetry(BaseModel):
    """The backup of the last update failed."""

    model_config = ConfigDict(extra="ignore")

    #: The update whose backup failed last.
    deploy_id: str
    reason: str
    #: Failures in a row.
    failures: int = 1
    next_at: datetime


class BackupRetryStore:
    def __init__(self, home: Path) -> None:
        self.path = home / BACKUP_RETRY_FILE

    def get(self) -> BackupRetry | None:
        return read_model(self.path, BackupRetry)

    def failed(
        self, deploy_id: str, reason: str, now: datetime, *, first_minutes: int, max_minutes: int
    ) -> BackupRetry:
        before = self.get()
        failures = before.failures + 1 if before else 1
        wait = retry_wait(failures - 1, first_minutes=first_minutes, max_minutes=max_minutes)
        retry = BackupRetry(
            deploy_id=deploy_id, reason=reason, failures=failures, next_at=now + wait
        )
        write_json(self.path, retry)
        return retry

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


def retry_wait(attempts: int, *, first_minutes: int, max_minutes: int) -> timedelta:
    """The wait after ``attempts`` tries: it doubles up to ``max_minutes``."""
    return timedelta(minutes=min(max_minutes, first_minutes * 2 ** min(attempts, 16)))
