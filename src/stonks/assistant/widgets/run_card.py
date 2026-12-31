"""A started job or lab run as a live card (CHAT-GENUI-12), and a finished
one with its verdict, deflated Sharpe or PBO and trial count, never a bare
Sharpe or return (CHAT-GENUI-13, principles section 1).

It reads a job as run_lab and the other starters return it, and the
``{"job", "result"}`` answer of wait_for_job, whose result is the typed
run result (a LabRunView for a lab run).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from stonks.assistant.widgets._base import Shaped

KIND = "run_card"
TOOLS = (
    "run_lab",
    "run_sweep",
    "run_backtest",
    "replay_strategy_plan",
    "run_draft_backtest",
    "run_draft_lab",
    "get_job",
    "wait_for_job",
)

_STATUS = {
    "pending": "queued",
    "queued": "queued",
    "running": "running",
    "succeeded": "succeeded",
    "done": "succeeded",
    "failed": "failed",
    "cancelled": "cancelled",
    "interrupted": "interrupted",
}
_VERDICT = {"pass": "passed", "fail": "failed", "survived": "passed", "did_not_survive": "failed"}
_VERDICT_WORDS = {
    "passed": "Survival tests passed",
    "failed": "Survival tests failed",
    None: "Survival tests not run",
}


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value)


def _seconds(start: Any, end: Any) -> int | None:
    if not isinstance(start, str) or not isinstance(end, str):
        return None
    try:
        a = datetime.fromisoformat(start.replace("Z", "+00:00"))
        b = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        return None
    return max(0, round((b - a).total_seconds()))


def _metric(result: dict[str, Any], test_id: str, key: str) -> float | None:
    for report in result.get("survival_reports") or []:
        if isinstance(report, dict) and report.get("test_id") == test_id:
            metrics = report.get("metrics")
            if isinstance(metrics, dict):
                return _num(metrics.get(key))  # pyright: ignore[reportUnknownMemberType]
    return None


def _finished(result: Any) -> dict[str, Any]:
    """The verdict facts of a finished run result; empty when it has none."""
    if not isinstance(result, dict):
        return {}
    verdict = _VERDICT.get(str(result.get("verdict") or result.get("robustness") or ""))
    trials = result.get("n_trials_run")
    out: dict[str, Any] = {
        "verdict": verdict,
        "deflatedSharpe": _metric(result, "deflated_sharpe", "dsr"),
        "pbo": _metric(result, "pbo", "pbo"),
        "trials": int(trials) if isinstance(trials, int) else None,
        "bestObjective": _num(result.get("best_score")),
    }
    if result.get("run_id"):
        out["runId"] = result["run_id"]
    return out


def shape(tool: str, arguments: dict[str, Any], result: Any, rows: int) -> Shaped | None:
    if not isinstance(result, dict):
        return None
    inner: Any = result.get("job")  # pyright: ignore[reportUnknownMemberType]
    job: dict[str, Any] = inner if isinstance(inner, dict) else result  # pyright: ignore[reportUnknownVariableType]
    job_id = job.get("job_id") or job.get("id")
    if not job_id:
        return None
    status = _STATUS.get(str(job.get("status", "queued")), "queued")
    raw_params: Any = job.get("params")
    params: dict[str, Any] = raw_params if isinstance(raw_params, dict) else {}  # pyright: ignore[reportUnknownVariableType]
    strategy = str(
        arguments.get("strategy")
        or params.get("strategy")
        or job.get("strategy")
        or job.get("kind")
        or tool
    )
    budget = job.get("trials_budget") or params.get("n_trials") or arguments.get("n_trials")
    budget = int(budget) if isinstance(budget, int) and budget > 0 else None
    done = job.get("trials_done")
    progress = _num(job.get("progress"))
    if done is None and budget and progress is not None:
        done = round(progress * budget)
    data: dict[str, Any] = {
        "jobId": job_id,
        "kind": job.get("kind"),
        "runId": job.get("run_id"),
        "strategy": strategy,
        "status": status,
        "trialsDone": done,
        "trialsBudget": budget,
        "etaS": _num(job.get("eta_seconds")),
        "elapsedS": _seconds(job.get("started_at"), job.get("finished_at")),
    }
    if status == "succeeded":
        typed = result.get("result") if inner is not None else job.get("result")  # pyright: ignore[reportUnknownMemberType]
        data.update(_finished(typed))
    run_id = data.get("runId")
    if status == "succeeded":
        facts = [_VERDICT_WORDS[data.get("verdict")]]
        if data.get("deflatedSharpe") is not None:
            facts.append(f"deflated Sharpe {data['deflatedSharpe']:g}")
        if data.get("pbo") is not None:
            facts.append(f"PBO {data['pbo']:g}")
        if data.get("trials") is not None:
            facts.append(f"{data['trials']} trials")
        markdown = f"{strategy}: " + ", ".join(facts) + "."
    else:
        markdown = f"{strategy}: job {job_id} is {status}."
    return Shaped(
        data=data,
        markdown=markdown,
        open_in=(
            {"path": f"/lab/ledger/{run_id}", "query": {}}
            if run_id
            else {"path": "/ops/jobs", "query": {"job": str(job_id)}}
        ),
        caption={"label": "backtest"},
    )
