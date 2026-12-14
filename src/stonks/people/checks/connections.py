"""Do the person's broker connections still work?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks
from stonks.people.facts import broker_name

EXPIRED = Problem(
    "broker_sign_in_expired",
    "warning",
    "{broker} no longer accepts their sign-in, so that account stopped updating.",
    "Ask them to open Broker connections and connect {broker} again. Only they can do it.",
)
FAILING = Problem(
    "broker_sync_failing",
    "warning",
    "The last {n} updates from {broker} failed.",
    "Stonks keeps trying. If it goes on for a day, ask them to connect {broker} again.",
)


class ConnectionsCheck(PersonCheck):
    key = "connections"
    problems = (EXPIRED, FAILING)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        rows = ctx.state.sql(
            "SELECT user_id, provider, status, consecutive_failures FROM broker_connections"
            f" WHERE user_id IN ({marks(people)}) ORDER BY created_at, id",
            [p.id for p in people],
        )
        for r in rows:
            broker = broker_name(r["provider"])
            if r["status"] == "error":
                yield Finding(r["user_id"], EXPIRED, {"broker": broker})
            elif int(r["consecutive_failures"]) >= ctx.settings.sync_failures:
                values: dict[str, str | int] = {
                    "broker": broker,
                    "n": int(r["consecutive_failures"]),
                }
                yield Finding(r["user_id"], FAILING, values)
