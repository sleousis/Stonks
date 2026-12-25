"""Did the person use the invite an admin sent?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem, marks

WAITING = Problem(
    "invite_waiting",
    "note",
    "They have not used their invite yet.",
    "Ask them to open the link. Send a new one if they lost it.",
    "resend_invite",
)
EXPIRED = Problem(
    "invite_expired",
    "blocked",
    "Their invite link no longer works, so they cannot sign in.",
    "Send a new invite.",
    "resend_invite",
)


class InviteCheck(PersonCheck):
    key = "invite"
    problems = (WAITING, EXPIRED)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        invited = [p for p in people if p.invited]
        if not invited:
            return
        open_links = {
            r["user_id"]
            for r in ctx.state.sql(
                "SELECT user_id FROM account_tokens WHERE purpose = 'invite'"
                " AND used_at IS NULL AND revoked_at IS NULL AND expires_at > ?"
                f" AND user_id IN ({marks(invited)})",
                [ctx.now.isoformat(timespec="seconds"), *(p.id for p in invited)],
            )
        }
        for p in invited:
            yield Finding(p.id, WAITING if p.id in open_links else EXPIRED)
