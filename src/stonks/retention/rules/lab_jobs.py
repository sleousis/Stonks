"""Finished lab jobs (REQ-LAB-PERF-6): the job rows of lab runs, sweeps,
backtests and the other lab kinds, with their stored result and progress
tree, are kept ``lab_job_days`` (180) after they end. A pruned id answers
404 ``job_expired``. The trial ledger rows a run wrote (``lab_runs``,
``lab_trials``) are never touched: a trigger refuses it anyway
(REQ-LAB-LEDG-9). Other jobs are pruned after 30 days by the
``api_housekeeping`` job (REQ-API-JOBS-13)."""

from __future__ import annotations

from datetime import timedelta

from stonks.retention.base import RetentionContext, RetentionRule, register_rule
from stonks.retention.settings import RetentionSettings


@register_rule
class LabJobsRule(RetentionRule):
    id = "lab_jobs"
    store = "state"
    tables = ("jobs",)
    #: A job row names the person who started it.
    personal = True
    removed_by = "the daily retention job. The trial ledger is never pruned."
    order = 36

    def keep(self, settings: RetentionSettings) -> str:
        return f"{settings.lab_job_days} days after the job ends"

    def apply(self, ctx: RetentionContext) -> dict[str, int]:
        from stonks.app.jobs import prune_finished_jobs
        from stonks.app.lab_jobs import LAB_RESULT_KINDS

        assert ctx.state is not None
        pruned = prune_finished_jobs(
            ctx.state,
            older_than=ctx.now - timedelta(days=ctx.settings.lab_job_days),
            kinds=LAB_RESULT_KINDS,
            dry_run=ctx.dry_run,
        )
        return {"pruned": pruned}
