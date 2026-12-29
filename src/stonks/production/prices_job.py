"""Whether the day's prices job ended before the tick (REQ-DATA-ING-13).

Scheduled jobs run on time offsets, not on each other: a late or failed
``ingest_prices`` run leaves the tick on the previous session's bars, and
the stale-price guard only notices after ``max_price_staleness_days``. The
tick reads the scheduler's own ledger (``scheduled_runs``) and, when the
prices run for its session did not succeed, says so in one sentence on
the tick report.

An install whose scheduler never ran ``ingest_prices`` (prices come from
the CLI or another tool) gets no sentence: there is no job to be late.
"""

from __future__ import annotations

from datetime import date

from stonks.logging import get_logger
from stonks.store.state import SqliteState

_log = get_logger(__name__)

#: The scheduler action that loads the day's prices.
PRICES_ACTION = "ingest_prices"

_TAIL = "so some prices may come from an earlier session"


def prices_job_note(state: SqliteState, session: date) -> str | None:
    """One plain sentence when the ``ingest_prices`` run for ``session``
    has not succeeded (it failed, was skipped, is still running or never
    ran), else ``None``. A session older than every kept run record says
    nothing, because retention removed the record (docs/retention.md).
    Never raises: a failed read says nothing."""
    try:
        first = state.sql(
            "SELECT MIN(as_of) AS day FROM scheduled_runs WHERE action = ?", [PRICES_ACTION]
        )[0]["day"]
        if first is None or session.isoformat() < first:
            return None
        rows = state.sql(
            "SELECT status FROM scheduled_runs WHERE action = ? AND as_of = ?",
            [PRICES_ACTION, session.isoformat()],
        )
    except Exception as exc:
        _log.warning("tick.prices_job_read_failed", error=str(exc))
        return None
    statuses = {str(r["status"]) for r in rows}
    if "succeeded" in statuses:
        return None
    day = session.isoformat()
    if "running" in statuses:
        return f"The prices job for {day} was still running when this tick read the lake, {_TAIL}."
    if "failed" in statuses:
        return f"The prices job for {day} failed before this tick, {_TAIL}."
    if "skipped" in statuses:
        return f"The prices job for {day} was skipped, {_TAIL}."
    return f"The prices job for {day} had not run when this tick started, {_TAIL}."
