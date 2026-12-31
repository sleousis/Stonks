"""Lab jobs of a disabled account (REQ-LAB-ROLE-11).

A disable cancels the person's queued lab jobs, so shared compute is not
spent for an account that no longer exists. A job that is already running
finishes: stopping it half way would leave a run with no verdict, and its
trials count in the ledger either way (P2). Its result stays readable by
admins only, because the person can no longer sign in.

The disable path (``auth.service``) calls :func:`cancel_queued_lab_jobs`
inside its own transaction.
"""

from __future__ import annotations

from typing import Any

from stonks.core.clock import SYSTEM_CLOCK
from stonks.logging import get_logger

_log = get_logger("stonks.lab.owner_jobs")

#: Job kinds that spend lab compute: backtests, lab runs and their data
#: fetch, sweeps, verify, signal IC, the Studio's tests, factor benches and factor tearsheets.
LAB_JOB_KINDS: frozenset[str] = frozenset(
    {
        "backtest",
        "lab_run",
        "lab_ensure",
        "lab_sweep",
        "lab_verify",
        "signal_ic",
        "studio_backtest",
        "studio_lab_run",
        "studio_lockbox",
        "factor_bench",
        "factor_tearsheet",
        "factor_rank_test",
        "ranking_model_train",
    }
)

#: The plain error a cancelled job carries.
DISABLED_OWNER_MESSAGE = "Cancelled because the account that queued it was disabled."


def cancel_queued_lab_jobs(state: Any, user_id: str, *, actor: str) -> list[str]:
    """Cancel every queued lab job ``user_id`` owns, with one audit row
    when any was cancelled. Running jobs are left to finish. Returns the
    cancelled job ids."""
    from stonks.accounts import AuditLog

    kinds = sorted(LAB_JOB_KINDS)
    marks = ", ".join("?" for _ in kinds)
    rows = state.sql(
        f"SELECT id FROM jobs WHERE owner_id = ? AND status = 'queued' AND kind IN ({marks})"
        " ORDER BY created_at, id",
        [user_id, *kinds],
    )
    now = SYSTEM_CLOCK.now().isoformat(timespec="microseconds")
    cancelled: list[str] = []
    for row in rows:
        cur = state.execute(
            "UPDATE jobs SET status = 'cancelled', finished_at = ?, error = ?"
            " WHERE id = ? AND status = 'queued'",
            [now, DISABLED_OWNER_MESSAGE, row["id"]],
        )
        if cur.rowcount:
            cancelled.append(str(row["id"]))
    if cancelled:
        AuditLog(state).record(
            actor,
            "lab.jobs.cancel_disabled",
            "user",
            user_id,
            details={"cancelled": len(cancelled), "jobs": cancelled},
        )
        _log.info("lab.jobs.cancel_disabled", user_id=user_id, cancelled=len(cancelled))
    return cancelled
