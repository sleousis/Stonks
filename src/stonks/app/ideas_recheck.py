"""The monthly check of the built-in ideas (REQ-LEAD-IDEA-3).

``recheck`` runs each idea that is due (no check that ran in the last
``every_days`` days) on current data through the lab, compares it with the
stored result and stores one ``idea_checks`` row per idea
(:mod:`stonks.ideas.recheck`). An idea with no stored result is not run:
it has nothing to compare with. The API and the weekly ``ideas_recheck``
scheduler action queue it as a job of kind ``ideas_recheck``, so each idea
is checked about once a month and one that could not run is tried again the
next week.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import UTC, date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.errors import ConflictError, NotFoundError
from stonks.app.jobs import Job, JobContext, JobRunner
from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.progress import counted, step
from stonks.ideas.catalog import Idea, builtin_ideas
from stonks.ideas.recheck import (
    RECHECK_EVERY_DAYS,
    IdeaCheck,
    compare,
    is_due,
    latest_checks,
    recheck_window,
    record_check,
)
from stonks.ideas.results import IdeaResult, load_results, standing
from stonks.lab.governance import lockbox_start
from stonks.logging import get_logger

_log = get_logger("stonks.app.ideas_recheck")

RECHECK_JOB = "ideas_recheck"

#: Runs one idea on a window and returns its result (the lab by default).
RunIdea = Callable[[Idea, date, date, Any, Any], IdeaResult]


class RecheckRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Idea ids, checked now whether due or not. Empty: every due idea.
    ids: list[str] = Field(default_factory=list, max_length=200)
    #: An idea is due this many days after its last check that ran.
    every_days: int = Field(default=RECHECK_EVERY_DAYS, ge=1, le=366)
    #: At most this many due ideas per run, the longest unchecked first, so
    #: one run stays inside the scheduler's time limit. The rest wait for
    #: the next weekly run.
    limit: int = Field(default=10, ge=1, le=200)
    #: Overrides ``[lab.verify].tolerance``.
    tolerance: float | None = Field(default=None, ge=0.0)
    #: Raise an operator alert when a result moved (the weekly job does).
    alert: bool = False


class RecheckResultView(BaseModel):
    #: Ideas run again, in catalogue order.
    checked: list[str]
    #: Ideas whose result moved beyond the tolerance.
    moved: list[str]
    #: Ideas that could not run. Each is tried again at the next run.
    failed: list[str]
    #: Ideas checked within ``every_days``.
    not_due: int = 0
    #: Ideas with no stored result to compare with.
    no_result: int = 0
    #: Due ideas past ``limit``, checked at the next run.
    left_for_next_run: int = 0
    alerted: bool = False


def _today() -> date:
    return SYSTEM_CLOCK.now().date()


class IdeasRecheckService:
    def __init__(
        self,
        context: Any,
        runner: JobRunner | None = None,
        *,
        run_idea: RunIdea | None = None,
        results: Callable[[], Mapping[str, IdeaResult]] | None = None,
        today: Callable[[], date] | None = None,
    ) -> None:
        self._ctx = context
        self._runner = runner
        self._run_idea_fn: RunIdea = run_idea or self._run_in_lab
        self._results = results or load_results
        self._today = today or _today
        if runner is not None:
            runner.register(
                RECHECK_JOB, self._handle, cancellable=True, operation=False, restart="wait"
            )

    def submit(self, request: RecheckRequest, *, owner_id: str | None = None) -> Job:
        if self._runner is None:  # pragma: no cover - wiring error
            raise ConflictError("no job runner: check in this process instead")
        return self._runner.submit(RECHECK_JOB, request.model_dump(mode="json"), owner_id=owner_id)

    def latest(self) -> dict[str, IdeaCheck]:
        """The newest check of each idea, what its entry shows."""
        with self._ctx.state() as state:
            return latest_checks(state)

    def recheck(
        self, request: RecheckRequest, *, checkpoint: Callable[[], None] | None = None
    ) -> RecheckResultView:
        """Check each due idea now. ``NotFoundError`` for an unknown id."""
        settings = self._ctx.settings
        tolerance = (
            settings.lab.verify.tolerance if request.tolerance is None else request.tolerance
        )
        today = self._today()
        lockbox = lockbox_start(today, int(settings.lab.lockbox.months))
        wanted = set(request.ids)
        ideas = [i for i in builtin_ideas() if not wanted or i.id in wanted]
        unknown = wanted - {i.id for i in ideas}
        if unknown:
            raise NotFoundError(f"no built-in idea {', '.join(sorted(unknown))}")
        stored = self._results()
        with self._ctx.state() as state:
            last = latest_checks(state, ran_only=True)
        due: list[Idea] = []
        no_result = not_due = left = 0
        for idea in ideas:
            if idea.id not in stored:
                no_result += 1
                continue
            prev = last.get(idea.id)
            if not wanted and not is_due(
                prev.checked_on if prev else None, today, every_days=request.every_days
            ):
                not_due += 1
                continue
            due.append(idea)
        if not wanted:
            # never checked first, then the oldest check, catalogue order within
            oldest = {i.id: (last[i.id].checked_on if i.id in last else date.min) for i in due}
            ranked = sorted(due, key=lambda i: oldest[i.id])
            due, left = ranked[: request.limit], len(ranked) - request.limit
        checked: list[str] = []
        moved: list[str] = []
        failed: list[str] = []
        if due:
            with (
                self._ctx.lake() as lake,
                self._ctx.state() as state,
                step("ideas", "Checking ideas", total=len(due), unit="idea") as progress,
            ):
                for idea in due:
                    if checkpoint is not None:
                        checkpoint()
                    progress.detail(idea.id)
                    check = self._check(
                        idea, stored[idea.id], today, lockbox, tolerance, lake, state
                    )
                    record_check(state, check)
                    if check.error is not None:
                        failed.append(idea.id)
                    else:
                        checked.append(idea.id)
                        if check.moved:
                            moved.append(idea.id)
                    progress.advance()
        alerted = bool(request.alert and moved) and self._alert(moved)
        return RecheckResultView(
            checked=checked,
            moved=moved,
            failed=failed,
            not_due=not_due,
            no_result=no_result,
            left_for_next_run=max(0, left),
            alerted=alerted,
        )

    def _check(
        self,
        idea: Idea,
        stored: IdeaResult,
        today: date,
        lockbox: date | None,
        tolerance: float,
        lake: Any,
        state: Any,
    ) -> IdeaCheck:
        start, end = recheck_window(stored, today=today, lockbox_start=lockbox)
        at = datetime.combine(today, SYSTEM_CLOCK.now().time(), UTC)
        try:
            current = self._run_idea_fn(idea, start, end, lake, state)
        except Exception as exc:  # one idea's failure never stops the rest
            _log.warning("ideas.recheck.failed", idea=idea.id, error=str(exc))
            return IdeaCheck(
                idea_id=idea.id,
                checked_at=at,
                state=standing(idea, stored).state,
                tolerance=tolerance,
                window_start=start,
                window_end=end,
                error="The check could not run on current data. It is tried again next week.",
            )
        changes = compare(stored, current, tolerance=tolerance)
        return IdeaCheck(
            idea_id=idea.id,
            checked_at=at,
            state=standing(idea, current).state,
            tolerance=tolerance,
            window_start=start,
            window_end=end,
            run_id=current.run_id,
            moved=bool(changes),
            changes=changes,
        )

    def _run_in_lab(self, idea: Idea, start: date, end: date, lake: Any, state: Any) -> IdeaResult:
        """The full robustness preset at real costs, never registered (the
        same request as the stored result, :func:`stonks.ideas.idea_request`)."""
        from stonks.app.lab import execute_lab_run
        from stonks.ideas.run import IDEA_COST_MODEL, idea_request, result_from_view
        from stonks.lab.catalog import load_strategy_class

        execution = execute_lab_run(
            self._ctx.settings,
            load_strategy_class(idea.strategy),
            idea_request(idea, start=start, end=end),
            lake=lake,
            state=state,
            fixed_params=dict(idea.params),
            started_by="scheduler",
        )
        return result_from_view(idea, execution.view(), cost_model=IDEA_COST_MODEL)

    def _alert(self, moved: list[str]) -> bool:
        from stonks.notify import Notification, notifier_from_settings

        try:
            notifier_from_settings(self._ctx.settings).notify(
                Notification(
                    level="info",
                    title=f"Built-in ideas: {counted(len(moved), 'result')} moved",
                    message="Checked again on current data: " + ", ".join(moved),
                    fields={"moved": moved},
                )
            )
        except Exception as exc:  # notifiers should not raise, guard anyway
            _log.error("ideas.recheck.alert_failed", error=str(exc))
            return False
        return True

    def _handle(self, params: dict[str, Any], ctx: JobContext) -> RecheckResultView:
        return self.recheck(RecheckRequest.model_validate(params), checkpoint=ctx.check_cancelled)
