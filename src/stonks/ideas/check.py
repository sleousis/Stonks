"""The build check of the built-in ideas (REQ-LEAD-IDEA-2).

Errors: a stored result that hides a failed test (its verdict says pass
while a test failed), one that did not run the whole preset or ran at zero
costs, one for other params than the idea's (stale), one with no tests,
and one for an idea that is not in the catalogue. A missing result is a
warning by default and an error with ``strict`` (``tools/ideas_check
--strict``), which the release uses once the first full run is stored.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field

from stonks.ideas.catalog import Idea
from stonks.ideas.results import IDEA_PRESET, IdeaResult, held_up
from stonks.lab.survival.registry import SUITE_PRESETS


@dataclass(frozen=True)
class IdeaIssue:
    idea_id: str
    code: str
    message: str


@dataclass
class IdeaCheckReport:
    errors: list[IdeaIssue] = field(default_factory=list[IdeaIssue])
    warnings: list[IdeaIssue] = field(default_factory=list[IdeaIssue])


def check_ideas(
    ideas: Sequence[Idea], results: Mapping[str, IdeaResult], *, strict: bool = False
) -> IdeaCheckReport:
    report = IdeaCheckReport()
    known = {i.id: i for i in ideas}
    for idea in ideas:
        result = results.get(idea.id)
        if result is None:
            issue = IdeaIssue(idea.id, "no_result", f"{idea.id} has no stored result")
            (report.errors if strict else report.warnings).append(issue)
            continue
        report.errors.extend(_result_issues(idea, result))
    for idea_id in sorted(set(results) - set(known)):
        report.errors.append(
            IdeaIssue(idea_id, "unknown_idea", f"a result is stored for unknown idea {idea_id}")
        )
    return report


def _result_issues(idea: Idea, result: IdeaResult) -> list[IdeaIssue]:
    out: list[IdeaIssue] = []

    def add(code: str, message: str) -> None:
        out.append(IdeaIssue(idea.id, code, f"{idea.id}: {message}"))

    if result.idea_id != idea.id:
        add("stale", f"the stored result is for {result.idea_id}")
    if result.strategy != idea.strategy or dict(result.params) != dict(idea.params):
        add("stale", "the stored result ran other settings: run it again")
    if not result.tests:
        add("no_tests", "the stored result holds no tests")
        return out
    ran = {t.test_id for t in result.tests}
    missing = [t for t in SUITE_PRESETS[IDEA_PRESET] if t not in ran]
    if result.preset != IDEA_PRESET or missing:
        add(
            "not_the_full_preset",
            f"the stored result must run the whole {IDEA_PRESET} preset"
            + (f", missing {', '.join(missing)}" if missing else ""),
        )
    if result.cost_model == "zero":
        add("zero_costs", "the stored result ran at zero costs")
    if result.verdict is not None and (result.verdict == "pass") != held_up(result):
        add("hides_a_failure", f"its verdict {result.verdict!r} disagrees with its tests")
    return out
