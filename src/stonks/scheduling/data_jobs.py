"""How long ago each scheduled data job last succeeded (REQ-DATA-FRESH-9).

Bar ages say whether prices arrived. They say nothing about splits and
dividends, borrow rates, calendars or universes, which go stale in silence.
This reads the scheduler's own runs for every job that fills the lake. The
health report and the Data page both show it. The alert for a missed run
stays with the deadline watchdog.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from stonks.scheduling.config import SchedulerConfig
from stonks.store.state import SqliteState

#: The scheduler actions that fill the lake, with what they bring.
DATA_ACTIONS: dict[str, str] = {
    "ingest_prices": "Prices",
    "ingest_metadata": "Splits, dividends and company details",
    "universes_refresh": "Universes",
    "calendars_refresh": "Calendars",
    "ingest_borrow": "Borrow rates",
    "ingest_fx": "Exchange rates",
    "backfill_topup": "Backfill top-up",
    "options_chain_snapshot": "Option chains",
    "estimates_refresh": "Analyst estimates",
}


@dataclass(frozen=True)
class DataJobAge:
    job: str
    action: str
    title: str
    #: When it last succeeded (``None``: never on this install).
    last_success_at: datetime | None
    #: The newest finished run, whatever came of it.
    last_run_at: datetime | None
    #: ``succeeded``, ``skipped`` or ``failed`` (``None``: never ran).
    last_status: str | None

    def age(self, now: datetime) -> timedelta | None:
        if self.last_success_at is None:
            return None
        return max(timedelta(0), now - self.last_success_at)


def data_job_ages(state: SqliteState, config: SchedulerConfig) -> list[DataJobAge]:
    """Every data job that is switched on, in the order of
    :data:`DATA_ACTIONS`. A run that had nothing to do is ``skipped`` and
    never counts as a success."""
    jobs = [j for j in config.jobs if j.enabled and j.action in DATA_ACTIONS]
    if not jobs:
        return []
    names = [j.name for j in jobs]
    marks = ",".join("?" * len(names))
    success = {
        r["job_name"]: r["at"]
        for r in state.sql(
            "SELECT job_name, MAX(finished_at) AS at FROM scheduled_runs"
            f" WHERE status = 'succeeded' AND job_name IN ({marks}) GROUP BY job_name",
            names,
        )
    }
    # SQLite takes the other columns from the row that holds the MAX
    latest = {
        r["job_name"]: r
        for r in state.sql(
            "SELECT job_name, status, MAX(finished_at) AS at FROM scheduled_runs"
            f" WHERE finished_at IS NOT NULL AND job_name IN ({marks}) GROUP BY job_name",
            names,
        )
    }
    order = list(DATA_ACTIONS)
    ages = [
        DataJobAge(
            job=j.name,
            action=j.action,
            title=DATA_ACTIONS[j.action],
            last_success_at=_when(success.get(j.name)),
            last_run_at=_when(latest[j.name]["at"]) if j.name in latest else None,
            last_status=latest[j.name]["status"] if j.name in latest else None,
        )
        for j in jobs
    ]
    return sorted(ages, key=lambda a: (order.index(a.action), a.job))


def _when(raw: str | None) -> datetime | None:
    return datetime.fromisoformat(raw) if raw else None
