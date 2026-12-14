"""Trying the previous release again after a rollback that failed too
(REQ-OPS-CD-21).

The new release failed its gate and applied no migration, and then the
previous release failed its gate as well. The launcher restarts whatever
``current.json`` names, but it cannot see an app that hangs, and it cannot
move the pointers. So the deployer runs the rollback again by itself, after
5, 10, 20 ... at most 60 minutes, until the previous release passes its gate
or another release is installed. What is left to try is one file in the
deploy home, so it survives a restart of the deployer.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from stonks.autodeploy.contract import CommitRef, ReleasePointer
from stonks.autodeploy.files import read_model, write_json

RETRY_FILE = "rollback_retry.json"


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


def retry_wait(attempts: int, *, first_minutes: int, max_minutes: int) -> timedelta:
    """The wait after ``attempts`` tries: it doubles up to ``max_minutes``."""
    return timedelta(minutes=min(max_minutes, first_minutes * 2 ** min(attempts, 16)))
