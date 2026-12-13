"""Keeps personal data out of the log (REQ-OPS-OBS-10): a line carries user
ids, never an email, a person's name or a broker account number.

Code does not log those fields (``tests/unit/test_log_privacy.py`` checks
every log call). This is the net for what arrives inside other text: a mail
server's refusal, a broker's error, a traceback. It runs on every line, both
structlog's and the standard library's.
"""

from __future__ import annotations

import logging
import re
from collections.abc import MutableMapping
from typing import Any

__all__ = ["PRIVATE_KEYS", "ScrubbingFormatter", "scrub_event", "scrub_handlers", "scrub_text"]

REDACTED = "[redacted]"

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

_EMAIL = re.compile(r"[A-Za-z0-9._%+\-]+@[A-Za-z0-9\-]+(?:\.[A-Za-z0-9\-]+)*\.[A-Za-z]{2,}")
#: Interactive Brokers accounts (``U1234567``, paper ``DU1234567``, advisor
#: ``F`` and ``DF``) and IBANs. An ISIN is 12 characters, so it never matches.
_ACCOUNT = re.compile(r"\b(?:D?[UF]\d{6,9}|[A-Z]{2}\d{2}[A-Z0-9]{11,30})\b")


def scrub_text(text: str) -> str:
    if "@" in text:
        text = _EMAIL.sub("[email]", text)
    return _ACCOUNT.sub("[account]", text)


def _scrub(value: Any) -> Any:
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {
            k: REDACTED if k in PRIVATE_KEYS and v is not None else _scrub(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple | set | frozenset):
        return [_scrub(v) for v in value]
    if isinstance(value, BaseException):
        return scrub_text(str(value))
    return value


def scrub_event(
    logger: Any, method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """The structlog processor. Runs after the traceback is formatted."""
    return _scrub(dict(event_dict))


class ScrubbingFormatter(logging.Formatter):
    """The same for lines of the standard library's loggers (uvicorn, broker
    and mail libraries), tracebacks included: scrubs what ``inner`` made."""

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self._inner = inner

    def format(self, record: logging.LogRecord) -> str:
        return scrub_text(self._inner.format(record))


def scrub_handlers(*loggers: str) -> None:
    """Scrub every handler the named loggers already have. Handlers of a
    test run or an embedding program keep their own formatter's look."""
    for name in loggers:
        for handler in logging.getLogger(name).handlers:
            if not isinstance(handler.formatter, ScrubbingFormatter):
                handler.setFormatter(ScrubbingFormatter(handler.formatter or logging.Formatter()))
