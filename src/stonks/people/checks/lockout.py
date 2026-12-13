"""Is the person locked out after failed sign-ins?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.accounts.users import normalize_email
from stonks.auth import lockout
from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem

LOCKED = Problem(
    "sign_in_locked",
    "blocked",
    "They are locked out after too many failed sign-ins. It ends by itself in {minutes} min.",
    "Ask if it was them. If it was, unlock them. If not, reset their password.",
    "unlock",
)


class LockoutCheck(PersonCheck):
    key = "lockout"
    problems = (LOCKED,)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        for p in people:
            key = normalize_email(p.user.email or p.id)
            wait = lockout.person_locked_for(ctx.state, ctx.auth, ctx.now, key)
            if wait is not None:
                yield Finding(p.id, LOCKED, {"minutes": max(1, -(-wait // 60))})
