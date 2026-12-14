"""Keeps personal data out of the log (REQ-OPS-OBS-10): a line carries user
ids, never an email, a person's name or a full broker account number.

Code does not log those fields (``tests/unit/test_log_privacy.py`` checks
every log call). The scrub in ``stonks.logging`` is the net for what arrives
inside other text. This module holds the private field names and the
formatter that runs the same scrub over a whole line of the standard
library's loggers, its traceback included.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from stonks.core.redact import redact

__all__ = ["PRIVATE_KEYS", "ScrubbingFormatter", "scrub_handlers"]

#: Fields whose whole value is private.
PRIVATE_KEYS = frozenset(
    {
        "email",
        "emails",
        "user_email",
        "to_address",
        "recipient",
        "display_name",
        "full_name",
        "user_name",
        "username",
        "person_name",
        "account_number",
        "account_no",
        "broker_account",
        "iban",
    }
)


class ScrubbingFormatter(logging.Formatter):
    """For lines of the standard library's loggers (uvicorn, broker and mail
    libraries), tracebacks included: scrubs what ``inner`` made."""

    def __init__(self, inner: logging.Formatter, scrub: Callable[[str], str] = redact) -> None:
        super().__init__()
        self._inner = inner
        self._scrub = scrub

    def format(self, record: logging.LogRecord) -> str:
        return self._scrub(self._inner.format(record))


def scrub_handlers(*loggers: str, scrub: Callable[[str], str] = redact) -> None:
    """Scrub every handler the named loggers already have. Handlers of a
    test run or an embedding program keep their own formatter's look."""
    for name in loggers:
        for handler in logging.getLogger(name).handlers:
            if not isinstance(handler.formatter, ScrubbingFormatter):
                inner = handler.formatter or logging.Formatter()
                handler.setFormatter(ScrubbingFormatter(inner, scrub))
