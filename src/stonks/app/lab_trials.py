"""A lab job's trials so far (docs/design/live-progress.md, section 5).

Trials land in the trial ledger as they finish (P2). ``lab_runs.job_id``
links the ledger run to the job that started it, so the console can list
the trials of a run that is still tuning. Before the run is pre-registered
there is no ledger run yet: the answer is an empty list with ``run_id``
null. Ownership is the job's (another user's job is a 404), checked by the
caller through ``JobService.get``.
"""

from __future__ import annotations

import math
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import NotFoundError
from stonks.app.jobs import Job, JobStatus
from stonks.app.trial_settings import TrialsSummary, trials_summary
from stonks.lab.trials import TrialLedger

#: Job kinds that run the lab (``lab_run``, the Studio's ``studio_lab_run``).
LAB_RUN_KINDS: frozenset[str] = frozenset({"lab_run", "studio_lab_run"})


class LabTrialView(BaseModel):
    trial_index: int
    params: dict[str, Any]
    score: float | None = Field(description="Objective score, null for a failed trial.")
    n_bars: int | None = None
    n_trades: int | None = Field(
        default=None,
        description="Round trips the trial made in the train window; null when not counted.",
    )
    status: Literal["ok", "failed"]
    seed: int | None = None
    #: 1 for the first trial recorded, then 2, ... (the order they finished
    #: in while the run tunes).
    finish_order: int | None = None


class LabRunTrials(TrialsSummary):
    job_id: str
    #: The ledger run, null until the job pre-registers it.
    run_id: str | None = None
    status: JobStatus
    #: Trials recorded so far, by ``trial_index``.
    trials: list[LabTrialView] = Field(default_factory=list)
    #: The tuning budget: how many trials the run plans.
    total_planned: int | None = None
    #: The best trial so far (the run's winner once it has one).
    best_index: int | None = None


def lab_run_trials(context: AppContext, job: Job) -> LabRunTrials:
    """The trials recorded so far for ``job``'s lab run."""
    if job.kind not in LAB_RUN_KINDS:
        raise NotFoundError(f"no lab run job with id {job.id!r}")
    planned = _budget(job.params)
    with context.state() as state:
        ledger = TrialLedger(state, context.settings.registry.artifacts_dir)
        run_id = ledger.run_id_for_job(job.id)
        if run_id is None:
            return LabRunTrials(job_id=job.id, status=job.status, total_planned=planned)
        run = ledger.run(run_id) or {}
        records = ledger.trials(run_id)
        order = ledger.finish_order(run_id)
    trials = [
        LabTrialView(
            trial_index=t.trial_index,
            params=t.params,
            score=t.score if _finite(t.score) else None,
            n_bars=t.n_bars,
            n_trades=t.n_trades,
            status=t.status,
            seed=t.seed,
            finish_order=order.get(t.trial_index),
        )
        for t in records
    ]
    best = run.get("best_trial_index")
    if best is None:
        scored = [t for t in trials if t.status == "ok" and t.score is not None]
        best = max(scored, key=lambda t: t.score or 0.0).trial_index if scored else None
    budget = run.get("budget")
    return LabRunTrials(
        job_id=job.id,
        run_id=run_id,
        status=job.status,
        trials=trials,
        total_planned=int(budget) if budget is not None else planned,
        best_index=None if best is None else int(best),
        **dict(trials_summary(run.get("strategy_class"), run.get("objective"), records)),
    )


def _budget(params: dict[str, Any]) -> int | None:
    value = params.get("budget")
    if value is None and isinstance(params.get("request"), dict):
        value = params["request"].get("budget")
    try:
        return None if value is None else int(value)
    except (TypeError, ValueError):
        return None


def _finite(x: Any) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False
