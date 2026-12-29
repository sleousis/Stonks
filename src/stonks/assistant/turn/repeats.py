"""A model that repeats itself: find the repeat and cut it (CHAT-FAIL-17)."""

from __future__ import annotations

REPEAT_WINDOW = 50
REPEAT_TIMES = 5
MAX_PERIOD = 400


def _repeat_period(text: str) -> int:
    """The period of a repeat at the end of ``text`` (0 when none): a
    stretch of at least 50 characters seen 5 times in a row (CHAT-FAIL-17)."""
    for period in range(1, MAX_PERIOD + 1):
        need = max(period, REPEAT_WINDOW) * REPEAT_TIMES
        if len(text) < need:
            break
        tail = text[-need:]
        if tail[period:] == tail[:-period]:
            return period
    return 0


def repeats(text: str) -> bool:
    return _repeat_period(text) > 0


def cut_repeat(text: str) -> str:
    """The text with the repeat cut to one copy."""
    period = _repeat_period(text)
    if not period:
        return text
    while len(text) >= 2 * period and text[-period:] == text[-2 * period : -period]:
        text = text[:-period]
    return text.rstrip()
