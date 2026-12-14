"""``EmailDomainPolicy``: may this address sign up? (REQ-ACCT-SIGNUP-7, 8).

:class:`DefaultEmailPolicy` checks syntax and normalizes with
``email-validator`` (no DNS or network lookups), refuses domains of known
disposable email providers (``disposable-email-domains``) when the setting
says ``block``, and applies the admin's block and allow lists. Neither
library's types leave this module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Callable, Collection
from functools import cache
from typing import Literal

from stonks.signup.settings import SignupSettings

RejectCode = Literal["email_invalid", "email_domain_blocked"]


class EmailRejected(ValueError):
    def __init__(self, code: RejectCode, message: str) -> None:
        super().__init__(message)
        self.code: RejectCode = code


class EmailDomainPolicy(ABC):
    @abstractmethod
    def check(self, email: str) -> str:
        """The normalized address, or :class:`EmailRejected`."""


@cache
def _disposable() -> frozenset[str]:
    from disposable_email_domains import blocklist

    return frozenset(d.lower() for d in blocklist)


def _syntax(email: str) -> tuple[str, str]:
    from email_validator import EmailNotValidError, validate_email

    try:
        result = validate_email(email.strip(), check_deliverability=False)
    except EmailNotValidError:
        raise EmailRejected(
            "email_invalid", "enter an email address like name@example.com"
        ) from None
    # The local part keeps its case in the RFC, but we store one spelling
    # (accounts.users.normalize_email lowercases the whole address).
    normalized = result.normalized.lower()
    return normalized, result.domain.lower()


def check_syntax(email: str) -> str:
    """The normalized address when its syntax is valid (no domain rules),
    else :class:`EmailRejected` ``email_invalid``."""
    return _syntax(email or "")[0]


def _in(domain: str, domains: Collection[str]) -> bool:
    """``domain`` or a parent of it is in ``domains``."""
    parts = domain.split(".")
    return any(".".join(parts[i:]) in domains for i in range(len(parts) - 1))


class DefaultEmailPolicy(EmailDomainPolicy):
    def __init__(
        self,
        settings: Callable[[], SignupSettings],
        *,
        disposable: Callable[[], Collection[str]] = _disposable,
    ) -> None:
        self._settings = settings
        self._disposable = disposable

    def check(self, email: str) -> str:
        normalized, domain = _syntax(email or "")
        s = self._settings()
        blocked = EmailRejected(
            "email_domain_blocked", "we can't accept this email provider; use another address"
        )
        if s.allowed_domains:
            if not _in(domain, set(s.allowed_domains)):
                raise blocked
            return normalized
        if _in(domain, set(s.blocked_domains)):
            raise blocked
        if s.disposable_email == "block" and _in(domain, self._disposable()):
            raise blocked
        return normalized
