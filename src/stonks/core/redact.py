"""Scrub free text before it is logged or shown: API tokens, bearer headers,
credential query parameters, Telegram bot tokens, emails, broker account
numbers and IBANs, for the app's log pipeline (``stonks.logging``). Standard
library only. The platform monitor ships on its own and keeps its own copy of
the credential patterns (``stonks.platform_monitor.redact``)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable

__all__ = ["REDACTED", "mask_account", "redact"]

REDACTED = "***"


def _mask_match(match: re.Match[str]) -> str:
    return mask_account(match.group(0))


_PATTERNS: tuple[tuple[re.Pattern[str], str | Callable[[re.Match[str]], str]], ...] = (
    # Authorization: Bearer <x> / Basic <x>
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    # Stonks API tokens (stk_...)
    (re.compile(r"\bstk_[A-Za-z0-9_-]{8,}"), "stk_" + REDACTED),
    # Telegram bot tokens: 123456789:AA...
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), REDACTED),
    # key=value credentials in URLs, query strings and log fields
    (
        re.compile(
            r"(?i)\b([\w-]*(?:token|secret|password|passwd|pwd|api_?key|chat_id)|key|"
            r"stonks_session|stonks_csrf)([\"']?\s*[=:]\s*[\"']?)([^&\s'\",<>]+)"
        ),
        r"\1\2" + REDACTED,
    ),
    # emails, in any script and URL-encoded too
    (
        re.compile(
            r"[^\s@\"'<>,;:()\[\]{}=/&?]+(?:@|%40)[^\s@\"'<>,;:()\[\]{}=/&?]+\.[^\W\d_]{2,}"
        ),
        REDACTED,
    ),
    # IBANs (15 to 34 characters, longer than any ISIN)
    (re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{11,30}\b"), REDACTED),
    # Interactive Brokers accounts: U1234567, DU1234567, F1234567
    (re.compile(r"\b(?:DU|DF|U|F)\d{5,9}\b"), _mask_match),
)


def mask_account(value: str) -> str:
    """A broker account as its letters and last two characters, never in
    full: ``U1234567`` reads ``U***67``."""
    if not value:
        return value
    letters = re.match(r"[A-Za-z]*", value)
    prefix = letters.group(0) if letters else ""
    return f"{prefix}{REDACTED}{value[-2:]}"


def redact(text: str, secrets: Iterable[str] = ()) -> str:
    """``text`` with every known secret value and credential shape replaced."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
