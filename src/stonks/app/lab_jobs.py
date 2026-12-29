"""Lab jobs after they end: the finish notice and how long they are kept.

- **Finish notice** (REQ-LAB-PROG-11). When a lab run, sweep, Studio lab
  run or verify that ran at least ``[lab] finish_notice_minutes`` (2) ends,
  the person who started it gets one notification on the channels they
  chose (web push, Telegram), with the verdict in words and a link. A job
  they cancelled, a short one they are likely still watching, and a job
  nobody owns (the weekly verify) tell no one. :class:`LabFinishNotices` is
  a job runner finish listener, so it hears every way a job ends: in this
  process, on a lab worker sharing the data folder (its own runner) and on
  a remote worker (its result lands through the server's store). The
  dedupe key is the job id, so a person never gets two.
- **Retention** (REQ-LAB-PERF-6). :data:`LAB_RESULT_KINDS` are the job
  kinds whose rows hold a lab result. The ``lab_jobs`` retention rule keeps
  them ``[retention] lab_job_days`` (180) after they end, and
  ``api_housekeeping`` leaves them alone. The trial ledger they point to is
  never pruned (REQ-LAB-LEDG-9).
"""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from urllib.parse import quote

from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.app.jobs import Job, JobStore
    from stonks.notify.events import Event

__all__ = [
    "FINISH_NOTICE_KINDS",
    "LAB_RESULT_KINDS",
    "LabFinishNotices",
    "finish_event",
]

_log = get_logger("stonks.app.lab_jobs")

#: Job kinds whose rows hold a lab result, kept by the ``lab_jobs``
#: retention rule (REQ-LAB-PERF-6).
LAB_RESULT_KINDS: tuple[str, ...] = (
    "backtest",
    "lab_run",
    "lab_sweep",
    "lab_verify",
    "options_backtest",
    "signal_ic",
    "studio_backtest",
    "studio_lab_run",
    "studio_lockbox",
)

#: Kinds that tell their owner when a long one ends, with the words for each.
FINISH_NOTICE_KINDS: dict[str, str] = {
    "lab_run": "lab run",
    "lab_sweep": "sweep",
    "lab_verify": "check of past results",
    "studio_lab_run": "Studio lab run",
    "studio_lockbox": "final check",
}

#: Kinds the Lab page follows from ``?job=``; the rest open on the Jobs page.
_LAB_PAGE_KINDS = frozenset({"lab_run", "lab_sweep"})


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def _verdict_words(job: Job) -> str:
    result = job.result if isinstance(job.result, dict) else {}
    if job.kind == "lab_sweep":
        passed = int(result.get("passed") or 0)
        total = passed + int(result.get("failed") or 0) + int(result.get("errors") or 0)
        return (
            f"{passed} of {_count(total, 'strategy', 'strategies')} survived the robustness tests."
        )
    if job.kind == "lab_verify":
        checked = int(result.get("checked") or 0)
        moved = len(result.get("moved") or [])
        if moved:
            return f"{moved} of {_count(checked, 'result', 'results')} moved since they were first scored."
        return "Every result still holds."
    if (result.get("summary") or {}).get("judged") is False:
        # A rule strategy that hardly traded: the result page gives no verdict
        # either (REQ-FLOW-HONEST-10).
        return "It made too few trades to judge the strategy."
    if result.get("verdict") == "pass":
        return "The strategy survived the robustness tests."
    return "The strategy did not survive the robustness tests."


def finish_event(job: Job, *, threshold_seconds: float) -> Event | None:
    """The notice for ``job``'s end, or ``None`` when it tells no one:
    another kind, no owner, a cancel, the notice turned off (0) or a run
    shorter than ``threshold_seconds``."""
    from stonks.notify.events import Audience, Event

    noun = FINISH_NOTICE_KINDS.get(job.kind)
    if noun is None or job.owner_id is None or threshold_seconds <= 0:
        return None
    if job.status not in ("succeeded", "failed", "interrupted"):
        return None
    if job.started_at is None or job.finished_at is None:
        return None
    if (job.finished_at - job.started_at).total_seconds() < threshold_seconds:
        return None
    if job.status == "succeeded":
        title, level, body = f"Your {noun} has finished", "info", _verdict_words(job)
    else:
        reason = job.error or "It stopped before the end."
        title, level, body = f"Your {noun} stopped", "warning", reason
    ref = quote(job.id, safe="")
    return Event(
        category="system",
        level=level,
        title=title,
        body=body,
        audience=Audience.users(job.owner_id),
        dedupe_key=f"lab_finished:{job.id}",
        # Written out, so tests/unit/test_notify_deep_links.py reads both pages.
        deep_link=f"/lab?job={ref}" if job.kind in _LAB_PAGE_KINDS else f"/ops/jobs?job={ref}",
    )


class LabFinishNotices:
    """A job runner finish listener that sends :func:`finish_event`.
    ``threshold_seconds`` is read on every end, so a settings change applies
    at once. A failure is logged and never reaches the job."""

    def __init__(
        self,
        store: JobStore,
        *,
        threshold_seconds: Callable[[], float],
        publish: Callable[[Event], Any],
    ) -> None:
        self._store = store
        self._threshold = threshold_seconds
        self._publish = publish

    def __call__(self, job_id: str) -> None:
        try:
            job = self._store.get(job_id)
            if job.kind not in FINISH_NOTICE_KINDS:
                return
            event = finish_event(job, threshold_seconds=float(self._threshold()))
            if event is not None:
                self._publish(event)
        except Exception as exc:  # a notice never fails or slows a job's end
            _log.warning("lab.finish_notice_failed", job_id=job_id, error=str(exc))
