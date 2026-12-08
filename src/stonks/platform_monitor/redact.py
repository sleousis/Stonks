"""Scrub log text before any view shows it: API tokens, bearer headers,
credential query parameters, Telegram bot tokens, emails and chat ids."""

from __future__ import annotations

import re

__all__ = ["REDACTED", "redact"]

REDACTED = "***"

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Authorization: Bearer <x> / Basic <x>
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), r"\1 " + REDACTED),
    # Stonks API tokens (stk_...)
    (re.compile(r"\bstk_[A-Za-z0-9_-]{8,}"), "stk_" + REDACTED),
    # Telegram bot tokens: 123456789:AA...
    (re.compile(r"\b\d{6,12}:[A-Za-z0-9_-]{30,}\b"), REDACTED),
    # key=value credentials in URLs, query strings and log fields
    (
        re.compile(
            r"(?i)\b(api_token|api_key|apikey|access_token|refresh_token|token|key|secret|"
            r"password|passwd|pwd|chat_id)([\"']?\s*[=:]\s*[\"']?)([^&\s'\",<>]+)"
        ),
        r"\1\2" + REDACTED,
    ),
    # emails
    (re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}"), REDACTED),
)


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """``text`` with every known secret value and credential shape replaced."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, REDACTED)
    for pattern, repl in _PATTERNS:
        text = pattern.sub(repl, text)
    return text
