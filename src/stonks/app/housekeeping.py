"""The daily ``api_housekeeping`` job.

- Deletes finished jobs older than ``[api] job_retention_days`` (30); their
  ids then answer 404 ``job_expired`` (REQ-API-JOBS-13). Lab jobs are left
  to the ``lab_jobs`` retention rule, which keeps them 180 days
  (REQ-LAB-PERF-6).
- Deletes the fitted strategies that passing lab runs kept for a later
  registration, once their job is gone (REQ-LAB-XAREA-7).
- Deletes kept Idempotency-Key answers past ``[api] idempotency_hours``
  (REQ-API-WRITE-2).
- Tells each person, once, that one of their API tokens expires within 7
  days (REQ-ACCT-TOK-8).

SQLite and the artifacts folder only, so every scheduler backend runs it the same way.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from stonks.app.idempotency import prune as prune_idempotency
from stonks.app.jobs import JobStore
from stonks.app.lab_jobs import LAB_RESULT_KINDS
from stonks.app.lab_register import prune_fitted
from stonks.auth.service import TOKEN_NOTICE_DAYS
from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger("stonks.app.housekeeping")

#: How long a pruned job id keeps answering ``job_expired``.
TOMBSTONE_DAYS = 365


def _iso(ts: datetime) -> str:
    return ts.astimezone(UTC).isoformat(timespec="seconds")


def run_api_housekeeping(
    settings: Any,
    *,
    clock: Callable[[], datetime] | None = None,
    notify_settings: Any = None,
) -> dict[str, int]:
    """One pass over the state file ``settings`` names. Returns counts."""
    now = (clock or (lambda: datetime.now(UTC)))()
    path = Path(settings.state.path)
    api = settings.api
    # Lab jobs are kept longer, by the ``lab_jobs`` retention rule (REQ-LAB-PERF-6).
    jobs = JobStore(path).prune(
        older_than=now - timedelta(days=api.job_retention_days), skip_kinds=LAB_RESULT_KINDS
    )
    with SqliteState(path) as state:
        keys = prune_idempotency(state, now=now, hours=api.idempotency_hours)
        tombstones = state.execute(
            "DELETE FROM pruned_jobs WHERE pruned_at < ?",
            [_iso(now - timedelta(days=TOMBSTONE_DAYS))],
        ).rowcount
        fitted = prune_fitted(state, settings.registry.artifacts_dir)
        notices = token_expiry_notices(state, now=now, notify_settings=notify_settings)
    counts = {
        "jobs_pruned": jobs,
        "lab_strategies_pruned": fitted,
        "idempotency_keys_pruned": keys,
        "job_tombstones_pruned": tombstones,
        "token_expiry_notices": notices,
    }
    _log.info("housekeeping.done", **counts)
    return counts


def token_expiry_notices(state: SqliteState, *, now: datetime, notify_settings: Any = None) -> int:
    """Tell the owner of every live token that expires within 7 days, once."""
    from stonks.notify.events import Audience, Event
    from stonks.notify.router import configured_router

    rows = state.sql(
        "SELECT id, user_id, name, expires_at FROM api_tokens"
        " WHERE revoked_at IS NULL AND expiry_notice_at IS NULL AND expires_at IS NOT NULL"
        " AND expires_at > ? AND expires_at <= ?",
        [_iso(now), _iso(now + timedelta(days=TOKEN_NOTICE_DAYS))],
    )
    if not rows:
        return 0
    router = configured_router(state, notify_settings)
    sent = 0
    for row in rows:
        day = datetime.fromisoformat(row["expires_at"]).date().isoformat()
        router.publish(
            Event(
                category="system",
                title="An API token expires soon",
                body=f"Your API token {row['name']} stops working on {day}. "
                "Make a new one under Profile, API tokens, and switch your scripts to it.",
                audience=Audience.users(row["user_id"]),
                dedupe_key=f"token_expiry:{row['id']}",
                deep_link="/profile",
            )
        )
        state.execute(
            "UPDATE api_tokens SET expiry_notice_at = ? WHERE id = ?", [_iso(now), row["id"]]
        )
        sent += 1
    return sent
