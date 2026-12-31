"""Long jobs after they end: the finish notice and how long lab jobs are kept.

- **Finish notice** (REQ-LAB-PROG-11, REQ-LAB-PROG-14). When a job that ran
  at least ``[lab] finish_notice_minutes`` (2) ends, the person who started
  it gets one notification on the channels they chose (web push, Telegram),
  with the verdict in words and a link, also when it failed. A job they
  cancelled, a short one they are likely still watching, and a job nobody
  owns (the weekly verify) tell no one. Every job kind is either in
  :data:`FINISH_NOTICE_KINDS` or in :data:`SILENT_KINDS` with the reason, and
  a test refuses a kind that is in neither. :class:`JobFinishNotices` is
  a job runner finish listener, so it hears every way a job ends: in this
  process, on a lab worker sharing the data folder (its own runner) and on
  a remote worker (its result lands through the server's store). The
  dedupe key is the job id, so a person never gets two.
- **Verdict** (:func:`job_outcome`). What a finished job found, as a code
  with its counts. The notice puts it in English words and the chat that
  started the job in the reader's language
  (:mod:`stonks.app.assistant_job_reports`), so the two always agree.
- **Retention** (REQ-LAB-PERF-6). :data:`LAB_RESULT_KINDS` are the job
  kinds whose rows hold a lab result. The ``lab_jobs`` retention rule keeps
  them ``[retention] lab_job_days`` (180) after they end, and
  ``api_housekeeping`` leaves them alone. The trial ledger they point to is
  never pruned (REQ-LAB-LEDG-9).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import quote

from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.app.jobs import Job, JobStore
    from stonks.notify.events import Event

__all__ = [
    "FINISH_NOTICE_KINDS",
    "LAB_RESULT_KINDS",
    "SILENT_KINDS",
    "JobFinishNotices",
    "JobOutcome",
    "finish_event",
    "job_outcome",
]

_log = get_logger("stonks.app.lab_jobs")

#: Job kinds whose rows hold a lab result, kept by the ``lab_jobs``
#: retention rule (REQ-LAB-PERF-6).
LAB_RESULT_KINDS: tuple[str, ...] = (
    "backtest",
    "factor_bench",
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
    "assistant_research": "research session",
    "backfill_topup": "data top-up",
    "backtest": "backtest",
    "backup": "backup",
    "calendars_refresh": "calendar update",
    "factor_bench": "factor bench",
    "factor_rank_test": "rank test",
    "factor_tearsheet": "factor report",
    "factor_values": "factor values",
    "ideas_recheck": "check of the built-in ideas",
    "index_fetch": "index update",
    "ingest": "data update",
    "lab_run": "lab run",
    "lab_sweep": "sweep",
    "lab_verify": "check of past results",
    "model_retrain": "model retraining",
    "options_backtest": "options backtest",
    "ranking_model_train": "ranking model training",
    "ranking_explain": "score breakdown",
    "ranking_scores": "ranked list",
    "raw_trades_fetch": "fetch of past trades",
    "screen_run": "screen",
    "signal_ic": "signal check",
    "studio_backtest": "Studio backtest",
    "studio_lab_run": "Studio lab run",
    "studio_lockbox": "final check",
    "universe_ensure": "data update",
    "universe_refresh": "universe update",
}

#: Kinds that send no finish notice, and why.
SILENT_KINDS: dict[str, str] = {
    "account_export": "accounts/data_export.py tells the person when the file is ready",
    "backup_prepare": "the app's own work before a backup",
    "backup_restore": "the app restarts on the restored data, so there is no one to tell",
    "calendar_push": "a short copy of your calendar, and its page shows the state",
    "chart_fetch": "a short fetch for one ticker, and its chart shows the end",
    "lab_ensure": "a step of a lab run or a Studio run, which tells when it ends",
    "lab_strategy_snapshot": "the app's own copy of a strategy's data",
    "price_alert_prices": "price alerts send their own notices",
    "screen_alerts_run": "screen alerts send their own notices",
    "tick": "the trading run sends its own notices",
}

#: Kinds the Lab page follows from ``?job=``; the rest open on the Jobs page.
_LAB_PAGE_KINDS = frozenset({"backtest", "lab_run", "lab_sweep", "signal_ic"})

#: Kinds that end as succeeded although a part of the work failed, and the
#: result field that counts or lists what failed.
_FAILED_PARTS: dict[str, str] = {
    "backfill_topup": "units_failed",
    "calendar_push": "failed",
    "calendars_refresh": "calendars_failed",
    "ideas_recheck": "failed",
    "model_retrain": "failed",
    "ranking_model_train": "untrained",
    "raw_trades_fetch": "failed",
}

#: What a finished job found. ``incomplete``: not all of the work succeeded. ``ready``: a result with no verdict of its own.
OutcomeCode = Literal[
    "survived",
    "not_survived",
    "unjudged",
    "untested",
    "sweep",
    "moved",
    "held",
    "partial",
    "incomplete",
    "ready",
]


@dataclass(frozen=True)
class JobOutcome:
    """The verdict of a job that succeeded: ``count`` of ``total`` for the
    codes that count something."""

    code: OutcomeCode
    count: int = 0
    total: int = 0


def _count(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def job_outcome(job: Job) -> JobOutcome:
    """What ``job`` found, read from its stored result only."""
    result = job.result if isinstance(job.result, dict) else {}
    if job.kind == "lab_sweep":
        passed = int(result.get("passed") or 0)
        total = passed + int(result.get("failed") or 0) + int(result.get("errors") or 0)
        return JobOutcome("sweep", passed, total)
    if job.kind == "lab_verify":
        checked = int(result.get("checked") or 0)
        moved = len(result.get("moved") or [])
        if not checked:  # nothing was compared, so nothing is claimed
            return JobOutcome("ready")
        return JobOutcome("moved" if moved else "held", moved, checked)
    if job.kind in ("lab_run", "studio_lab_run"):
        if (result.get("summary") or {}).get("judged") is False:
            # A rule strategy that hardly traded: the result page gives no
            # verdict either (REQ-FLOW-HONEST-10).
            return JobOutcome("unjudged")
        return JobOutcome("survived" if result.get("verdict") == "pass" else "not_survived")
    if job.kind in ("backtest", "studio_backtest"):
        return JobOutcome("untested")
    if job.kind in ("ingest", "universe_ensure"):
        failed = int(result.get("tickers_failed") or 0)
        if failed:
            stored = result.get("tickers_ok", result.get("tickers_fetched"))
            return JobOutcome("partial", failed, failed + int(stored or 0))
    if job.kind == "assistant_research" and result.get("status") == "failed":
        # the job succeeds also when the model stopped answering
        return JobOutcome("incomplete")
    if result.get(_FAILED_PARTS.get(job.kind, "")):
        return JobOutcome("incomplete")
    return JobOutcome("ready")


def _verdict_words(outcome: JobOutcome) -> str:
    n, total = outcome.count, outcome.total
    match outcome.code:
        case "survived":
            return "The strategy survived the robustness tests."
        case "not_survived":
            return "The strategy did not survive the robustness tests."
        case "unjudged":
            return "It made too few trades to judge the strategy."
        case "untested":
            return "The result is ready. A backtest alone does not show that a strategy holds up."
        case "sweep":
            return (
                f"{n} of {_count(total, 'strategy', 'strategies')} survived the robustness tests."
            )
        case "moved":
            return (
                f"{n} of {_count(total, 'result', 'results')} moved since they were first scored."
            )
        case "held":
            return "Every result still holds."
        case "partial":
            return f"{n} of {_count(total, 'ticker', 'tickers')} could not be updated."
        case "incomplete":
            return "Not all of it worked. Open it to see what went wrong."
        case "ready":
            return "The result is ready."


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
        title, level, body = f"Your {noun} has finished", "info", _verdict_words(job_outcome(job))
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
        deep_link=f"/lab?job={ref}"
        if job.kind in _LAB_PAGE_KINDS
        else f"/lab/factors/bench?job={ref}"
        if job.kind == "factor_bench"
        else f"/ops/jobs?job={ref}",
    )


class JobFinishNotices:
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
            _log.warning("job.finish_notice_failed", job_id=job_id, error=str(exc))
