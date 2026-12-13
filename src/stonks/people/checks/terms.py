"""Did the person accept the current legal documents?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.accounts.consents import ConsentService
from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem

DUE = Problem(
    "terms_not_accepted",
    "warning",
    "They have not accepted the current terms and notices, so they can look but change nothing.",
    "Ask them to open Stonks and accept them. Nobody can accept them for someone else.",
)


class TermsCheck(PersonCheck):
    key = "terms"
    problems = (DUE,)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        consents = ConsentService(ctx.state)
        for p in people:
            if consents.due(p.id, ctx.consent_versions):
                yield Finding(p.id, DUE)
