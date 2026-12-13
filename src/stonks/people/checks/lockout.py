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

ADDRESS_LOCKED = Problem(
    "address_locked",
    "blocked",
    "Too many sign-ins failed from an address they use, so they are refused there."
    " It ends by itself in {minutes} min.",
    "Someone else on the same network may have caused it. Unlocking lets everyone there try again.",
    "unlock",
)


class LockoutCheck(PersonCheck):
    key = "lockout"
    problems = (LOCKED, ADDRESS_LOCKED)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        for p in people:
            key = normalize_email(p.user.email or p.id)
            lock = lockout.person_lock(ctx.state, ctx.auth, ctx.now, key)
            if lock is not None:
                problem = ADDRESS_LOCKED if lock.address_only else LOCKED
                yield Finding(p.id, problem, {"minutes": max(1, -(-lock.seconds // 60))})
