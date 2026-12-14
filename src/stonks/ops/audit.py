"""Audit rows for backups (REQ-OPS-BAK-20, P41).

Taking, verifying, pruning and restoring a backup each write one
``audit_log`` row: the actor, the backup id (``target_id``) and the
outcome (``details.outcome``: ``succeeded`` or ``failed``). The console,
the API, the scheduler and the ``stonks backup`` commands all go through
:func:`audit_backup`.

An audit write that fails is logged and never fails the backup itself:
a full disk, the very thing a backup may hit, must not also cost the
backup.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from contextlib import AbstractContextManager
from pathlib import Path
from typing import Any, Literal

from stonks.accounts.audit import AuditLog
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.ops.audit")

BackupAction = Literal["backup.create", "backup.verify", "backup.prune", "backup.restore"]
Outcome = Literal["succeeded", "failed"]
TARGET_KIND = "backup"
#: Why a backup was deleted: nobody picks one, the retention policy does.
PRUNE_REASON = "the retention policy no longer keeps it"

#: Opens the state DB for one write (``AppContext.state`` in the server).
StateOpener = Callable[[], AbstractContextManager[SqliteState]]


def audit_backup(
    open_state: StateOpener,
    *,
    actor: str,
    action: BackupAction,
    backup_id: str | None,
    outcome: Outcome,
    details: Mapping[str, Any] | None = None,
) -> None:
    """Write one backup audit row; log and go on when it cannot be written."""
    try:
        with open_state() as state:
            AuditLog(state).record(
                actor,
                action,
                TARGET_KIND,
                backup_id,
                details={**(details or {}), "outcome": outcome},
            )
    except Exception as exc:
        _log.error(
            "backup.audit_failed",
            action=action,
            backup_id=backup_id,
            error_type=type(exc).__name__,
            error=str(exc),
        )


def state_at(path: str | Path) -> StateOpener:
    """An opener for the state DB at ``path`` (the CLI). A missing file is
    not created: there is nothing to audit into."""
    from contextlib import contextmanager

    @contextmanager
    def opener() -> Iterator[SqliteState]:
        if not Path(path).is_file():
            raise FileNotFoundError(f"no state DB at {path}")
        state = SqliteState(path)
        try:
            yield state
        finally:
            state.close()

    return opener
