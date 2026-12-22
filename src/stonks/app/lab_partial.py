"""What a lab run that ended without a verdict leaves behind (REQ-LAB-STATE-2).

A cancelled, timed-out or crashed run has no result, but its trials are in
the trial ledger and its progress tree says which stages finished. This view
puts both in one answer, so the console can show them under "Stopped before
the verdict". It never carries a verdict: when the ledger holds one (the run
was judged and only saving the strategy failed), ``has_verdict`` says so and
the ledger page shows it.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from stonks.app.context import AppContext
from stonks.app.errors import ConflictError
from stonks.app.jobs import Job, JobProgress, JobStatus
from stonks.app.lab_trials import LabRunTrials, lab_run_trials
from stonks.lab.trials import TrialLedger

#: The verdicts a judged run can have; anything else is no verdict.
_JUDGED = ("pass", "fail")


class LabStageView(BaseModel):
    """One stage of the run, as far as it got."""

    key: str
    label: str
    state: Literal["done", "stopped", "not_reached"]
    #: Units done of those planned (trials, tests), when the stage counts any.
    done: int = 0
    total: int | None = None
    unit: str | None = None


class LabRunPartial(BaseModel):
    job_id: str
    run_id: str | None = Field(
        default=None, description="The ledger run; null when it stopped before the search began."
    )
    status: JobStatus
    reason: str | None = Field(
        default=None, description="Why it ended, in plain words; null for a plain cancel."
    )
    has_verdict: bool = Field(
        description="The run was judged before it ended. Its verdict is in the ledger."
    )
    stages: list[LabStageView] = Field(default=[], description="The run's stages, in order.")
    n_trials_run: int = Field(default=0, description="Trials this run recorded.")
    n_trials_class: int = Field(
        default=0, description="Trials of the strategy across every recorded run (P2)."
    )
    trials: LabRunTrials


def lab_run_partial(context: AppContext, job: Job) -> LabRunPartial:
    """What ``job`` had finished when it ended. A ``ConflictError`` while it
    is queued or running, and once it has succeeded (it has a result)."""
    trials = lab_run_trials(context, job)  # NotFoundError for another kind of job
    if not job.is_terminal:
        raise ConflictError(f"job {job.id} is still {job.status}")
    if job.status == "succeeded":
        raise ConflictError(f"job {job.id} finished: read its result instead")
    judged, n_class = False, 0
    if trials.run_id is not None:
        with context.state() as state:
            ledger = TrialLedger(state, context.settings.registry.artifacts_dir)
            run = ledger.run(trials.run_id) or {}
            judged = run.get("verdict") in _JUDGED
            if run.get("strategy_class"):
                n_class = ledger.n_trials(str(run["strategy_class"]))
    return LabRunPartial(
        job_id=job.id,
        run_id=trials.run_id,
        status=job.status,
        reason=job.error if job.status != "cancelled" else None,
        has_verdict=judged,
        stages=_stages(job.progress_tree),
        n_trials_run=len(trials.trials),
        n_trials_class=n_class,
        trials=trials,
    )


def _stages(tree: JobProgress | None) -> list[LabStageView]:
    """The stages of the frozen progress tree. A skipped stage was not part
    of this run, so it is left out."""
    out: list[LabStageView] = []
    for node in tree.root.children if tree is not None else []:
        if node.status == "skipped":
            continue
        state: Literal["done", "stopped", "not_reached"] = (
            "done"
            if node.status == "done"
            else "not_reached"
            if node.status == "pending" or node.started_at is None
            else "stopped"
        )
        out.append(
            LabStageView(
                key=node.key,
                label=node.label,
                state=state,
                done=node.done,
                total=node.total,
                unit=node.unit,
            )
        )
    return out
