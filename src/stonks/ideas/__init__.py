"""Built-in ideas and their stored results (REQ-LEAD-IDEA-1, -2).

``builtin.toml`` holds the ideas, ``results/`` one stored robustness run per
idea. See ``docs/strategies/ideas.md``.
"""

from __future__ import annotations

from stonks.ideas.catalog import BUILTIN_FILE, Idea, builtin_ideas, load_ideas
from stonks.ideas.check import IdeaCheckReport, IdeaIssue, check_ideas
from stonks.ideas.results import (
    IDEA_PRESET,
    RESULTS_DIR,
    IdeaResult,
    IdeaStanding,
    IdeaTest,
    failed_tests,
    held_up,
    load_results,
    save_result,
    standing,
    standings,
)
from stonks.ideas.run import IDEA_COST_MODEL, idea_request, result_from_view

__all__ = [
    "BUILTIN_FILE",
    "IDEA_COST_MODEL",
    "IDEA_PRESET",
    "RESULTS_DIR",
    "Idea",
    "IdeaCheckReport",
    "IdeaIssue",
    "IdeaResult",
    "IdeaStanding",
    "IdeaTest",
    "builtin_ideas",
    "check_ideas",
    "failed_tests",
    "held_up",
    "idea_request",
    "load_ideas",
    "load_results",
    "result_from_view",
    "save_result",
    "standing",
    "standings",
]
