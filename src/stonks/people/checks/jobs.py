"""Did the person's own jobs fail lately?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks
from stonks.people.facts import FAILED_JOBS

FAILED = Problem(
    "jobs_failed",
    "warning",
    "{n} of their jobs failed in the last {days} days.",
    "Read the reasons under Failed jobs. Data reasons are yours to fix, the rest are theirs.",
)


class JobsCheck(PersonCheck):
    key = "jobs"
    problems = (FAILED,)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        rows = ctx.state.sql(
            f"SELECT owner_id, COUNT(*) AS n FROM jobs WHERE owner_id IN ({marks(people)})"
            f" AND {FAILED_JOBS} GROUP BY owner_id",
            [*(p.id for p in people), ctx.since],
        )
        for r in rows:
            yield Finding(
                r["owner_id"], FAILED, {"n": int(r["n"]), "days": ctx.settings.window_days}
            )
