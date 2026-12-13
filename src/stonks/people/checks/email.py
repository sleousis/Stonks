"""Did the person confirm their email?"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from stonks.people.base import CheckContext, Finding, Person, PersonCheck, Problem

NOT_CONFIRMED = Problem(
    "email_not_confirmed",
    "blocked",
    "They have not confirmed their email, so they cannot sign in.",
    "Send the confirmation email again and ask them to look in their spam folder.",
    "resend_confirmation",
)
NO_MAIL = Problem(
    "email_not_confirmed_no_mail",
    "blocked",
    "They have not confirmed their email, and this server cannot send email.",
    "Set up email sending on the server, then send the confirmation again.",
)


class EmailCheck(PersonCheck):
    key = "email"
    problems = (NOT_CONFIRMED, NO_MAIL)

    def find(self, ctx: CheckContext, people: Sequence[Person]) -> Iterable[Finding]:
        for p in people:
            if p.user.needs_email_confirm and p.user.status == "active":
                yield Finding(p.id, NOT_CONFIRMED if ctx.email_works else NO_MAIL)
