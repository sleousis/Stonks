"""Running the built-in ideas through the lab (REQ-LEAD-IDEA-1).

:func:`idea_request` is the lab request of one idea: the full robustness
preset at real costs, its hypothesis recorded first, never registered.
:func:`result_from_view` keeps what the stored result needs from the run.
``stonks ideas run`` drives both (``stonks.cli_ideas``).
"""

from __future__ import annotations

from datetime import date, datetime
from typing import TYPE_CHECKING

from stonks.core.clock import SYSTEM_CLOCK
from stonks.ideas.catalog import Idea
from stonks.ideas.results import IDEA_PRESET, IdeaResult, IdeaTest

if TYPE_CHECKING:  # pragma: no cover
    from stonks.app.lab import CostModelName, LabRunRequest, LabRunView

#: Real costs: the same preset the lab offers as ``realistic`` (BL-13).
IDEA_COST_MODEL: CostModelName = "realistic"


def idea_request(
    idea: Idea, *, start: date, end: date, cost_model: CostModelName = IDEA_COST_MODEL
) -> LabRunRequest:
    """The lab request that produces ``idea``'s stored result."""
    from stonks.app.lab import LabRunRequest
    from stonks.app.strategies import StrategyRef
    from stonks.lab.catalog import strategy_catalog

    if cost_model == "zero":
        raise ValueError("an idea's result needs real costs, not zero")
    cls = strategy_catalog()[idea.strategy]
    return LabRunRequest(
        strategy=StrategyRef(
            class_path=f"{cls.__module__}:{cls.__name__}", params=dict(idea.params)
        ),
        universe=list(idea.tickers),
        universe_id=idea.universe_id,
        start=start,
        end=end,
        preset=IDEA_PRESET,  # type: ignore[arg-type]
        cost_model=cost_model,
        hypothesis=idea.hypothesis,
        premortem=f"It fails in: {idea.fails_in}",
    )


def result_from_view(
    idea: Idea,
    view: LabRunView,
    *,
    cost_model: str,
    git_sha: str | None = None,
    run_at: datetime | None = None,
) -> IdeaResult:
    """The stored result of ``idea`` from its finished lab run."""
    if view.start is None or view.end is None:
        raise ValueError("the lab run reported no window")
    return IdeaResult(
        idea_id=idea.id,
        strategy=idea.strategy,
        params=dict(idea.params),
        preset=IDEA_PRESET,
        cost_model=cost_model,
        start=view.start,
        end=view.end,
        tests=[
            IdeaTest(
                test_id=r.test_id,
                passed=r.passed,
                not_needed=r.not_needed,
                metrics=dict(r.metrics),
            )
            for r in view.survival_reports
        ],
        verdict=view.verdict,
        run_id=view.run_id,
        run_at=run_at or SYSTEM_CLOCK.now(),
        n_trials=view.n_trials_class,
        git_sha=git_sha,
    )
