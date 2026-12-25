"""Is the second factor set up, and do its codes still work?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks

MISSING = Problem(
    "no_authenticator",
    "warning",
    "They have no authenticator app set up.",
    "Ask them to sign in. Stonks walks them through it and they can do nothing else before.",
)

CODES_OFF = Problem(
    "codes_off",
    "blocked",
    "Their sign-in codes are off after too many wrong codes in a row.",
    "Ask if it was them. Then reset their authenticator app, and their password if it was not"
    " them.",
)


class AuthenticatorCheck(PersonCheck):
    key = "authenticator"
    problems = (MISSING, CODES_OFF)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        locked = {
            r["id"]
            for r in ctx.state.sql(
                f"SELECT id FROM users WHERE mfa_locked_at IS NOT NULL AND id IN ({marks(people)})",
                [p.id for p in people],
            )
        }
        for p in people:
            if p.invited:
                continue  # the invite comes first, and its own check says so
            if not p.mfa_enrolled:
                yield Finding(p.id, MISSING)
            elif p.id in locked:
                yield Finding(p.id, CODES_OFF)
