"""What the lab's trials view needs beside the trials themselves
(docs/design/live-progress.md, section 5).

A search varies a few settings and keeps the rest; a strategy such as
``investments_swing`` has about 40. The view shows the varied ones as
columns and the shared ones once, so the server says which is which: the
CLI, the MCP tools and the console then agree. It also names the objective
the scores are in and says when the scores cannot be told apart (every
trial scored 0 because none traded, or every trial scored the same).
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field

from stonks.app.catalog import ParameterInfo, parameter_infos
from stonks.lab.trials import TrialRecord
from stonks.logging import get_logger

_log = get_logger(__name__)

#: Why the scores cannot be told apart, from the trials that ran:
#: ``no_trades`` none of them traded (so all scored 0), ``some_no_trades``
#: some did not trade, ``all_zero`` all scored 0 and the trade counts are
#: unknown (runs recorded before they were counted), ``all_equal`` all
#: scored the same non-zero figure.
ScoreNote = Literal["no_trades", "some_no_trades", "all_zero", "all_equal"]


class TrialsSummary(BaseModel):
    """The frame of a run's trials: objective, spec, tuned and fixed settings."""

    objective: str | None = Field(default=None, description="The objective the scores are in.")
    objective_label: str | None = Field(
        default=None, description='The objective in words ("Sharpe"); null when unknown.'
    )
    parameters: list[ParameterInfo] = Field(
        default=[],
        description="The strategy's parameter spec; empty when its class cannot be loaded.",
    )
    tuned: list[str] = Field(
        default=[],
        description="Settings the search varied: tunable in the spec or different between "
        "trials, in spec order.",
    )
    fixed: dict[str, Any] = Field(
        default={},
        description="Settings every trial that ran shared and the search did not tune.",
    )
    score_note: ScoreNote | None = Field(
        default=None,
        description="Why the scores cannot be told apart, or null when they can (at least "
        "two trials that ran are needed).",
    )


def trials_summary(
    strategy_class: str | None, objective: str | None, trials: Sequence[TrialRecord]
) -> TrialsSummary:
    """The summary of ``trials`` of a run of ``strategy_class`` scored by
    ``objective``. Never raises: an unknown class or objective just leaves
    its part empty."""
    parameters = _parameters(strategy_class)
    order = [p.name for p in parameters]
    ran = [t for t in trials if t.status == "ok"]
    names = list(order)
    for t in ran:
        names.extend(sorted(k for k in t.params if k not in names))
    varied = {n for n in names if _varies(n, ran)}
    tunable = {p.name for p in parameters if p.tunable}
    tuned = [n for n in names if n in varied or n in tunable]
    fixed: dict[str, Any] = {}
    if ran:
        first = ran[0].params
        fixed = {n: first[n] for n in names if n not in tuned and n in first and n not in varied}
    return TrialsSummary(
        objective=objective,
        objective_label=_objective_label(objective),
        parameters=parameters,
        tuned=tuned,
        fixed=fixed,
        score_note=score_note(trials),
    )


def score_note(trials: Sequence[TrialRecord]) -> ScoreNote | None:
    """The note on ``trials``' scores (:data:`ScoreNote`), from the trials
    that ran; ``None`` with fewer than two of them or when nothing is off."""
    ran = [t for t in trials if t.status == "ok" and math.isfinite(t.score)]
    if len(ran) < 2:
        return None
    counts = [t.n_trades for t in ran]
    known = all(c is not None for c in counts)
    if known and all(c == 0 for c in counts):
        return "no_trades"
    if len({t.score for t in ran}) == 1:
        return "all_zero" if ran[0].score == 0 and not known else "all_equal"
    if any(c == 0 for c in counts):
        return "some_no_trades"
    return None


def _varies(name: str, trials: Sequence[TrialRecord]) -> bool:
    values = [t.params.get(name, _MISSING) for t in trials]
    return any(v != values[0] for v in values[1:])


_MISSING = object()


def _parameters(strategy_class: str | None) -> list[ParameterInfo]:
    if not strategy_class:
        return []
    from stonks.lab.catalog import resolve_strategy

    try:
        return parameter_infos(resolve_strategy(strategy_class))
    except Exception as exc:  # a removed or renamed class: show the trials alone
        _log.info("lab.trials.spec_unavailable", strategy_class=strategy_class, error=str(exc))
        return []


def _objective_label(objective: str | None) -> str | None:
    if not objective:
        return None
    from stonks.lab.objectives import objective_label

    try:
        return objective_label(objective)
    except ValueError:
        return None
