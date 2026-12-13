"""Do notifications reach the person?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks

FAILING = Problem(
    "notifications_failing",
    "warning",
    "{n} of their notifications did not arrive in the last {days} days.",
    "Send a test. If it does not arrive, ask them to turn notifications on again on their device.",
    "send_test",
)
NOWHERE = Problem(
    "notifications_nowhere",
    "note",
    "No phone, browser or chat is set up, so their alerts show only inside Stonks.",
    "If they expect alerts on a phone, ask them to open Notifications and turn one on.",
)


class NotificationsCheck(PersonCheck):
    key = "notifications"
    problems = (FAILING, NOWHERE)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        rows = ctx.state.sql(
            "SELECT user_id, COUNT(*) AS n FROM notification_deliveries"
            f" WHERE user_id IN ({marks(people)}) AND status = 'dead' AND updated_at >= ?"
            " GROUP BY user_id",
            [*(p.id for p in people), ctx.since],
        )
        failing = {r["user_id"]: int(r["n"]) for r in rows}
        for p in people:
            if p.id in failing:
                days = ctx.settings.window_days
                yield Finding(p.id, FAILING, {"n": failing[p.id], "days": days})
            elif not any(
                c.targets(ctx.state, p.id) for name, c in ctx.channels.items() if name != "log"
            ):
                yield Finding(p.id, NOWHERE)
