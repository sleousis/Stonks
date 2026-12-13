"""Did the person reach one of their limits today?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks

REACHED = Problem(
    "limit_reached",
    "warning",
    "They reached one of their limits today, so Stonks refused some of their requests.",
    "Daily limits start again at midnight UTC. You can raise a limit for everyone in Settings.",
)


class LimitsCheck(PersonCheck):
    key = "limits"
    problems = (REACHED,)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        # ``quotas.service`` writes one row per person, limit and day.
        rows = ctx.state.sql(
            "SELECT DISTINCT target_id FROM audit_log WHERE action = 'quota.exceeded'"
            f" AND target_kind = 'user' AND target_id IN ({marks(people)}) AND created_at >= ?",
            [*(p.id for p in people), ctx.now.astimezone(UTC).date().isoformat()],
        )
        for r in rows:
            yield Finding(r["target_id"], REACHED)
