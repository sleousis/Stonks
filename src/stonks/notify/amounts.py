"""Hide money amounts in notification text (REQ-BOOKS-INT-5).

A person who turns on *Hide amounts in notifications* gets every channel
message (web push, Telegram, email, webhook) with its money amounts masked.
The currency stays, so ``Bought 10 AAPL for $1,901.00`` reads ``Bought 10
AAPL for $•••``. Quantities, tickers and percentages stay: a notification
still says what happened and how much in percent, never how much money.

An amount is a number next to a currency sign (``$ € £ ¥ ₹ ₣``) or a
three-letter currency code (``1,234.56 USD``, ``EUR 12``). A bare number
with no currency is left alone, so a producer writes an amount with its
currency.
"""

from __future__ import annotations

import re

#: What a hidden amount reads as.
MASK = "•••"

_CODES = (
    "USD|EUR|GBP|CHF|JPY|CAD|AUD|NZD|SEK|NOK|DKK|PLN|CZK|HUF|HKD|SGD|CNY|INR|ZAR|ILS|TRY|MXN|BRL"
)
_NUMBER = r"[+\-−]?\d(?:[\d,.'  ]*\d)?(?:\s?[kKmMbB](?![a-zA-Z]))?"
_SIGN = r"[$€£¥₹₣]"

_PATTERNS = (
    # $1,234.56   +€250.10   -£3   US$12
    re.compile(rf"(?P<lead>[+\-−]?(?:[A-Z]{{1,2}})?{_SIGN}\s?){_NUMBER}"),
    # 1,234.56 USD   12 EUR
    re.compile(rf"(?<![\w.]){_NUMBER}(?P<tail>\s?(?:{_CODES})\b)"),
    # USD 1,234.56   EUR12
    re.compile(rf"(?P<lead>\b(?:{_CODES})\s?){_NUMBER}"),
)


def _keep_currency(match: re.Match[str]) -> str:
    groups = match.groupdict()
    lead = (groups.get("lead") or "").lstrip("+-−")
    return f"{lead}{MASK}{groups.get('tail') or ''}"


def hide_amounts(text: str) -> str:
    """``text`` with every money amount masked and its currency kept."""
    for pattern in _PATTERNS:
        text = pattern.sub(_keep_currency, text)
    return text
