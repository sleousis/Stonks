"""Stored results of the built-in ideas and how each one stands
(REQ-LEAD-IDEA-1, -2).

A result is one full robustness run (:data:`IDEA_PRESET`) at real costs,
stored as ``results/<idea id>.json`` next to the catalogue so it ships and
is reviewed with the code. Its standing is worked out from the tests it
holds, never from a stored flag: an idea held up only when every test that
judged it passed (:func:`stonks.core.protocols.survived`). One that did not
hold up stays listed with its failed tests in words (P2, P3).
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from stonks.app.serialize import FiniteFloat
from stonks.core.protocols import SurvivalReport, survived
from stonks.ideas.catalog import Idea
from stonks.lab.survival.base import TEST_LABELS

#: The robustness preset every idea's stored result runs.
IDEA_PRESET = "promotion"
#: Where the shipped results live.
RESULTS_DIR = Path(__file__).with_name("results")

Standing = Literal["no_result", "held_up", "did_not_hold_up"]
WORDS: dict[Standing, str] = {
    "no_result": "No result yet",
    "held_up": "Held up",
    "did_not_hold_up": "Did not hold up",
}


class IdeaTest(BaseModel):
    """One robustness test of a stored result."""

    model_config = ConfigDict(frozen=True)

    test_id: str
    passed: bool
    #: The test had nothing to judge (REQ-FLOW-HONEST-17): neither pass nor fail.
    not_needed: bool = False
    metrics: dict[str, FiniteFloat] = Field(default_factory=dict[str, FiniteFloat])


class IdeaResult(BaseModel):
    """One idea's stored lab result."""

    model_config = ConfigDict(frozen=True)

    idea_id: str
    strategy: str
    params: dict[str, Any]
    preset: str
    #: The cost model every backtest of the run used (``zero`` is refused).
    cost_model: str
    start: date
    end: date
    tests: list[IdeaTest]
    #: The verdict the run reported. The check refuses one that disagrees
    #: with ``tests``, so a failed test can never be hidden behind it.
    verdict: Literal["pass", "fail"] | None = None
    run_id: str
    run_at: datetime
    #: Every trial of the strategy class across the ledger (P2).
    n_trials: int = 0
    git_sha: str | None = None


def held_up(result: IdeaResult) -> bool:
    """Whether every test that judged the idea passed."""
    return survived(
        SurvivalReport(t.test_id, t.passed, {}, not_needed=t.not_needed)
        for t in result.tests
    )


def failed_tests(result: IdeaResult) -> list[str]:
    """The failed tests in words, in run order."""
    return [_label(t.test_id) for t in result.tests if not t.passed and not t.not_needed]


def _label(test_id: str) -> str:
    return TEST_LABELS.get(test_id) or test_id.replace("_", " ").capitalize()


@dataclass(frozen=True)
class IdeaStanding:
    idea_id: str
    state: Standing
    words: str
    #: The failed tests in words (empty unless it did not hold up).
    failed: list[str] = field(default_factory=list[str])
    #: When the stored result was run, None without one.
    checked_on: date | None = None


def standing(idea: Idea, result: IdeaResult | None) -> IdeaStanding:
    """How ``idea`` stands on its stored result."""
    if result is None:
        return IdeaStanding(idea.id, "no_result", WORDS["no_result"])
    state: Standing = "held_up" if held_up(result) else "did_not_hold_up"
    failed = failed_tests(result) if state == "did_not_hold_up" else []
    return IdeaStanding(idea.id, state, WORDS[state], failed, result.run_at.date())


def save_result(result: IdeaResult, directory: Path = RESULTS_DIR) -> Path:
    """Write ``result`` as ``<idea id>.json``, replacing an older one."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{result.idea_id}.json"
    body = json.dumps(result.model_dump(mode="json"), indent=2, sort_keys=True)
    path.write_text(body + "\n", encoding="utf-8")
    return path


def load_results(directory: Path = RESULTS_DIR) -> dict[str, IdeaResult]:
    """Every stored result, keyed by the file's idea id."""
    if not directory.is_dir():
        return {}
    out: dict[str, IdeaResult] = {}
    for path in sorted(directory.glob("*.json")):
        out[path.stem] = IdeaResult.model_validate_json(path.read_text(encoding="utf-8"))
    return out


def standings(
    ideas: tuple[Idea, ...] | list[Idea], results: Mapping[str, IdeaResult]
) -> list[IdeaStanding]:
    """Each idea's standing, in catalogue order."""
    return [standing(i, results.get(i.id)) for i in ideas]
