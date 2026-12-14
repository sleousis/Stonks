"""Hide money amounts in notification text (REQ-BOOKS-INT-5).

No channel message (web push, Telegram, email, webhook) states a money
amount (``stonks.notify.router.outgoing_text``). A person who turns on
hidden amounts also gets bare numbers written like money masked, and their
answers to Telegram commands.
The currency stays, so ``Bought 10 AAPL for $1,901.00`` reads ``Bought 10
AAPL for $•••``. Quantities, tickers and percentages stay: a notification
still says what happened and how much in percent, never how much money.

An amount is a number next to a currency sign (``$ € £ ¥ ₹ ₣``) or a
three-letter currency code (``1,234.56 USD``, ``EUR 12``). A bare number
with no currency is left alone, unless the caller asks for ``bare``: then a
number written like money (two decimals or thousands commas, ``10,123.00``)
is masked too, because risk and halt reasons write a book's value that way.
Percentages, share counts, multiples and ratios stay.
:func:`hide_for_category` picks ``bare`` for a notification: every category
but the market ones, whose numbers are public prices, not a person's money.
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


#: A number written like money with no currency beside it.
_BARE = re.compile(
    r"(?<![\w.,:/\-])[+\-−]?(?:\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+\.\d{2})"
    r"(?![\d%]|[.,:/\-]\d|\s?%|x\b|\s(?:shares?|rows?|times)\b)"
)
#: A word before the number that says it is no money amount.
_NO_MONEY_BEFORE = re.compile(r"\b(?:ratio|sharpe|ir|p|beta|multiple)(?:\s(?:is|of))?\s$", re.I)

#: Categories whose numbers are market data, never from a person's books.
MARKET_CATEGORIES = frozenset({"price_alert", "event_alert", "screen_alert"})


def _hide_bare(match: re.Match[str]) -> str:
    if _NO_MONEY_BEFORE.search(match.string[: match.start()]):
        return match.group(0)
    return MASK


def hide_amounts(text: str, *, bare: bool = False) -> str:
    """``text`` with every money amount masked and its currency kept.
    ``bare`` masks numbers written like money without a currency too."""
    for pattern in _PATTERNS:
        text = pattern.sub(_keep_currency, text)
    return _BARE.sub(_hide_bare, text) if bare else text


def hide_for_category(text: str, category: str) -> str:
    """``text`` of one notification with its money amounts masked. A market
    alert keeps its public prices."""
    return text if category in MARKET_CATEGORIES else hide_amounts(text, bare=True)
