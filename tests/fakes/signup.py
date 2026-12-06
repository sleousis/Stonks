"""Fakes for open sign-up tests: a mailer that keeps what it would send,
a captcha with a fixed answer and an offline breached-password screen."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from stonks.signup.captcha import CaptchaVerifier
from stonks.signup.mailer import AccountEmail, TransactionalMailer
from stonks.store.state import SqliteState

BASE_URL = "https://stonks.test"


@dataclass
class SentEmail:
    user_id: str | None
    to: str
    email: AccountEmail

    def token(self) -> str:
        """The single-use token in the email's link (after ``#t=``)."""
        found = re.search(r"#t=([A-Za-z0-9_\-]+)", self.email.body)
        assert found, self.email.body
        return found.group(1)


@dataclass
class FakeMailer(TransactionalMailer):
    works: bool = True
    sent: list[SentEmail] = field(default_factory=list)

    @property
    def available(self) -> bool:
        return self.works

    @property
    def base_url(self) -> str | None:
        return BASE_URL if self.works else None

    def queue(
        self, state: SqliteState, *, user_id: str | None, to: str, email: AccountEmail
    ) -> None:
        self.sent.append(SentEmail(user_id, to, email))

    def last(self, purpose: str | None = None) -> SentEmail:
        found = [s for s in self.sent if purpose is None or s.email.purpose == purpose]
        assert found, f"no {purpose or ''} email sent"
        return found[-1]


class FakeCaptcha(CaptchaVerifier):
    def __init__(self, answer: bool = True) -> None:
        self.answer = answer
        self.seen: list[tuple[str | None, str | None]] = []

    def verify(self, token: str | None, ip: str | None) -> bool:
        self.seen.append((token, ip))
        return self.answer
