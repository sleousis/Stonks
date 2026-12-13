"""Is the account open at all?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem

DELETED = Problem(
    "account_deleted",
    "note",
    "This account was deleted.",
    "Nothing to fix. The row stays so old records keep their author.",
)
DISABLED = Problem(
    "account_disabled",
    "blocked",
    "This account is disabled, so they cannot sign in.",
    "Enable the account when they should have access again.",
    "enable",
)
WAITING = Problem(
    "waiting_for_approval",
    "blocked",
    "This account waits for an admin, so they cannot use it yet.",
    "Approve the account if you know who it is.",
    "approve",
)


class AccountCheck(PersonCheck):
    key = "account"
    problems = (DELETED, DISABLED, WAITING)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        for p in people:
            if p.user.deleted:
                yield Finding(p.id, DELETED)
            elif p.user.status != "active":
                yield Finding(p.id, DISABLED)
            elif p.user.approval == "pending":
                yield Finding(p.id, WAITING)
