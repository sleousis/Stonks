"""Is the second factor set up?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem

MISSING = Problem(
    "no_authenticator",
    "warning",
    "They have no authenticator app set up.",
    "Ask them to sign in. Stonks walks them through it and they can do nothing else before.",
)


class AuthenticatorCheck(PersonCheck):
    key = "authenticator"
    problems = (MISSING,)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        for p in people:
            if not p.mfa_enrolled:
                yield Finding(p.id, MISSING)
