"""The scheduler's run records (``scheduled_runs``): about 2,500 a day on a
default install, most of them a job that fires every few minutes and has
nothing to do.

Kept whatever their age:

- a run of a job that can send, change or cancel orders: it belongs to the
  trading history. Only the fires of an all-day job that had nothing to do
  go, like those of any other;
- a run still marked running;
- a run that passed on a retry: a metric counts them, and a count that goes
  down would read as a restart;
- per job the newest run, the newest run the schedule started (the catch-up
  starts from it) and the newest success (its age is what a person asks for).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings
from stonks.scheduling.config import LIVE_ORDER_ACTIONS
from stonks.scheduling.runs import MANUAL_PREFIX, RECOVERED_SQL

#: Jobs whose runs are part of the trading history: the ones that send or
#: change orders, the kill switch's cancels, the regular investing plans and
#: the intraday engine.
TRADING_HISTORY_ACTIONS = LIVE_ORDER_ACTIONS | {
    "halt_cancels",
    "plans",
    "futures_roll",
    "engine_start",
    "engine_stop",
}

#: Rows removed per statement. Each one is its own short write, so a first
#: run over a long history never holds the state file.
BATCH_ROWS = 5_000

#: The run key of a job that fires on an interval is a UTC instant. A job
#: that fires once a day has the day as its key.
_INTERVAL_KEY = "____-__-__T%"


@register_rule
class ScheduledRunsRule(RetentionRule):
    id = "scheduled_runs"
    store = "state"
    tables = ("scheduled_runs",)
    removed_by = "the daily retention job"
    order = 35

    def keep(self, settings: RetentionSettings) -> str:
        return (
            f"{settings.scheduled_run_days} days, {settings.skipped_run_days} days when a job"
            " that fires all day had nothing to do"
        )

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        assert ctx.state is not None
        due, params = _due(ctx)
        if ctx.dry_run:
            rows = ctx.state.sql(f"SELECT COUNT(*) AS n FROM scheduled_runs WHERE {due}", params)
            return {"pruned": int(rows[0]["n"])}
        pruned = 0
        while True:
            gone = ctx.state.execute(
                "DELETE FROM scheduled_runs WHERE rowid IN"
                f" (SELECT rowid FROM scheduled_runs WHERE {due} LIMIT {BATCH_ROWS})",
                params,
            ).rowcount
            pruned += max(0, gone)
            if gone < BATCH_ROWS:
                return {"pruned": pruned}


def _due(ctx: RetentionContext) -> tuple[str, list[str]]:
    """The SQL condition of the rows that may go, and its values."""
    old = _iso(ctx.now - timedelta(days=ctx.settings.scheduled_run_days))
    idle = _iso(ctx.now - timedelta(days=ctx.settings.skipped_run_days))
    newest = _newest_runs(ctx)
    history = sorted(TRADING_HISTORY_ACTIONS)
    measured = sorted(_measured_actions())
    due = (
        f"scheduled_for < ? AND status != 'running' AND ({RECOVERED_SQL}) IS NOT TRUE"
        f" AND id NOT IN ({_marks(newest)})"
        f" AND ((scheduled_for < ? AND action NOT IN ({_marks(history)}))"
        f" OR (status = 'skipped' AND run_key LIKE '{_INTERVAL_KEY}'"
        f" AND action NOT IN ({_marks(measured)})))"
    )
    return due, [idle, *newest, old, *history, *measured]


def _newest_runs(ctx: RetentionContext) -> list[str]:
    """Per job the runs that stay whatever their age."""
    assert ctx.state is not None
    jobs = ctx.state.sql("SELECT DISTINCT job_name FROM scheduled_runs")
    keep: set[str] = set()
    for job in jobs:
        for clause in ("1", f"run_key NOT LIKE '{MANUAL_PREFIX}%'", "status = 'succeeded'"):
            rows = ctx.state.sql(
                f"SELECT id FROM scheduled_runs WHERE job_name = ? AND {clause}"
                " ORDER BY scheduled_for DESC, started_at DESC LIMIT 1",
                [job["job_name"]],
            )
            keep.update(str(r["id"]) for r in rows)
    return sorted(keep)


def _measured_actions() -> set[str]:
    """Jobs a service level counts for the whole quarter, idle runs too
    (docs/slo.md)."""
    from stonks.slo.levels._deadline import DeadlineLevel
    from stonks.slo.service import registered_levels

    return {level.action for level in registered_levels() if isinstance(level, DeadlineLevel)}


def _marks(values: list[str]) -> str:
    return ",".join("?" * len(values))


def _iso(when: datetime) -> str:
    # The fixed format scheduled_runs stores, so text comparison is by time.
    return when.astimezone(UTC).isoformat(timespec="microseconds")
