"""Why a broker refused an order, as one plain sentence (REQ-LEAD-BRK-9).

Each broker refuses in its own codes and words. The trader reads
``orders.status_reason``, so it holds one sentence from :data:`SENTENCES`,
the same for every broker. The console shows it in Greek through its
catalogue (``web/src/app/core/i18n/el.json``), whose keys are these English
sentences. A test fails when one has no Greek.

An adapter that knows why passes ``reason=`` to ``OrderRejectedError``.
Otherwise :func:`classify` reads the broker's words. Words nobody knows are
quoted without their code and with account numbers hidden
(:data:`QUOTED_REASON`). The raw text goes to the log where the refusal is
caught.

A new broker maps its codes to these reasons. A new reason is one entry in
:data:`RefusalReason`, one sentence and its Greek.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Literal

RefusalReason = Literal[
    "not_enough_money",
    "not_enough_shares",
    "price_step",
    "price_too_far",
    "price_band",
    "no_price",
    "too_small",
    "too_large",
    "size_step",
    "whole_shares",
    "whole_position",
    "no_short",
    "short_off",
    "not_allowed",
    "account_blocked",
    "api_off",
    "not_offered",
    "halted",
    "closed",
    "order_type",
    "too_many_orders",
    "crosses_own_order",
    "currency",
    "no_account",
    "not_live_yet",
    "real_money_off",
    "read_only",
    "stage_unknown",
    "not_recorded",
    "incomplete",
    "market_paused",
    "market_limit_only",
    "market_sells_only",
    "market_maintenance",
    "market_unread",
]

SENTENCES: Mapping[RefusalReason, str] = {
    "not_enough_money": "The account does not have enough money for this order.",
    "not_enough_shares": "The account does not hold enough of this to sell.",
    "price_step": "The price does not fit the steps this market trades in.",
    "price_too_far": "The price is too far from the market price.",
    "price_band": (
        "Stonks did not send this order. Its price moved too far, or there was no price to check"
        " it against."
    ),
    "no_price": "There was no current price to work out the cost of this order.",
    "too_small": "The order is smaller than the broker accepts.",
    "too_large": "The order is larger than the broker accepts.",
    "size_step": "The broker does not accept this quantity. It sells this in fixed lots.",
    "whole_shares": "The broker does not trade fractions of this.",
    "whole_position": "The broker sells this position only as a whole.",
    "no_short": "The broker has no shares to lend, so this cannot be sold short now.",
    "short_off": "This account does not sell short.",
    "not_allowed": (
        "The account is not allowed to trade this. Check its trading permissions at the broker."
    ),
    "account_blocked": (
        "The broker does not let this account trade now. Ask the broker for the reason."
    ),
    "api_off": (
        "The broker does not let programs trade in this account. Turn that on at the broker."
    ),
    "not_offered": "The broker does not offer this.",
    "halted": "The exchange has halted trading in it.",
    "closed": "The market was closed for this order.",
    "order_type": "The broker does not take this kind of order here.",
    "too_many_orders": "The account has too many open orders at the broker.",
    "crosses_own_order": "The order would trade against another open order of this account.",
    "currency": "The money could not be changed into the currency of this order.",
    "no_account": "No broker account is set up for this order. Check the connection.",
    "not_live_yet": (
        "This portfolio cannot open positions with real money yet. See its steps in Going live."
    ),
    "real_money_off": (
        "Real money is switched off for this broker in Stonks. An admin can turn it on."
    ),
    "read_only": "This portfolio only reads its broker account for now, so no order is sent.",
    "stage_unknown": (
        "Stonks could not check that this portfolio may trade real money, so it sent nothing."
    ),
    "not_recorded": "Stonks could not save this order first, so it was not sent.",
    "incomplete": "The order was not complete, so it was not sent.",
    "market_paused": "The exchange takes no new orders in this market for now. Nothing was sent.",
    "market_limit_only": (
        "The exchange takes only limit orders in this market for now. Nothing was sent."
    ),
    "market_sells_only": "The exchange takes only sells in this market for now. Nothing was sent.",
    "market_maintenance": "The exchange is down for maintenance. Nothing was sent.",
    "market_unread": ("The exchange did not say whether this market is open, so nothing was sent."),
}

#: The sentences of a market the exchange paused (REQ-LEAD-COIN-10). The
#: order never left, so it may go out again under its own id.
PAUSED_SENTENCES: frozenset[str] = frozenset(
    words for reason, words in SENTENCES.items() if reason.startswith("market_")
)

#: The broker refused and said nothing.
NO_REASON = "The broker gave no reason."
#: Words nobody knows, quoted.
QUOTED_REASON = 'The reason given was: "{words}".'
#: The longest broker text quoted to a person.
QUOTE_MAX = 200

#: ``IBKR 201 during submit of c1: `` and the like in front of the message.
_CODE = re.compile(
    r"^\s*(?:(?:IBKR\s+)?\d+(?:\s+during\s+[^:]{1,80})?|etoro refused the order"
    r"|(?:etoro|alpaca)\s[^:]{1,120}\(HTTP \d+\)|alpaca rejected order [^:]{1,120})\s*:\s*",
    re.IGNORECASE,
)
_REASON = re.compile(r"^\s*order rejected\s*-?\s*reason\s*:?\s*", re.IGNORECASE)
_ACCOUNT = re.compile(r"\b[A-Z]{1,3}\d{5,}\b")
_QUOTED = re.compile(r'^The reason given was: ".*"\.$', re.DOTALL)

#: What a broker's words mean, first match wins.
_WORDS: tuple[tuple[str, RefusalReason], ...] = (
    (r"wash trade|crosses? (an|your) (open|own)", "crosses_own_order"),
    (r"not fractionable|fractional|whole (shares|units)", "whole_shares"),
    (
        r"insufficient (qty|quantity|shares|position)|enough shares|exceeds .*position",
        "not_enough_shares",
    ),
    (r"(maximum|max|too many) .*(open|working|active) orders", "too_many_orders"),
    (
        r"insufficient ([\w-]+ )?(funds|money|cash|balance|margin|equity|credit)"
        r"|funds .*insufficient|buying power|available funds|enough (money|cash|funds)"
        r"|exceeds? .*(cash|margin)|initial margin",
        "not_enough_money",
    ),
    (
        r"minimum (price )?(variation|tick)|price does not conform|number of ticks",
        "price_step",
    ),
    (
        r"percentage constraint|out of the range|price (cap|limits?|band)|too far",
        "price_too_far",
    ),
    (
        r"(smaller|less|lower) than the minimum|below .*minimum|minimum (order|size)",
        "too_small",
    ),
    (r"size constraint|exceeds .*maximum|above .*maximum|larger than", "too_large"),
    (r"unsupported order type|order type .*(not|incompatible)", "order_type"),
    (
        r"not (allowed|permitted|enabled|eligible) .*\bshort"
        r"|\bshort(ing| sell(ing)?| sales?)? (is |are )?(not (allowed|permitted|enabled)|disabled)",
        "short_off",
    ),
    (r"\b(short|shortable|borrow|locate)\b", "no_short"),
    (
        r"not (available or )?allowed|trading permission|insufficient permission|not permitted"
        r"|ineligible",
        "not_allowed",
    ),
    (r"account .*(blocked|restricted|suspended|closed)", "account_blocked"),
    (r"\bhalt(ed)?\b", "halted"),
    (r"(market|exchange) (is )?closed|outside .*(trading|market) hours", "closed"),
    (
        r"no security definition|not available for trading|not tradable|contract expired",
        "not_offered",
    ),
)
_MEANING: tuple[tuple[re.Pattern[str], RefusalReason], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), reason) for pattern, reason in _WORDS
)


def classify(raw: str | None) -> RefusalReason | None:
    """What a broker's own words mean, or ``None`` when nobody knows."""
    text = _message(raw)
    return next((reason for pattern, reason in _MEANING if pattern.search(text)), None)


def refusal_sentence(raw: str | None, reason: RefusalReason | None = None) -> str:
    """One plain sentence for a refusal: from ``reason`` when the adapter
    knows it, else from the broker's words. A sentence of ours comes back
    unchanged."""
    if reason is None:
        if raw is not None and (raw in all_sentences() or _QUOTED.match(raw)):
            return raw
        reason = classify(raw)
    if reason is not None:
        return SENTENCES[reason]
    return _quote(raw)


def rejection_words(exc: BaseException) -> str:
    """The sentence for an ``OrderRejectedError``."""
    return refusal_sentence(str(exc), getattr(exc, "reason", None))


def all_sentences() -> tuple[str, ...]:
    """Every fixed sentence, for the catalogue check."""
    return (*SENTENCES.values(), NO_REASON)


def _message(raw: str | None) -> str:
    return _REASON.sub("", _CODE.sub("", raw or ""))


def _quote(raw: str | None) -> str:
    from stonks.notify.store import redact_text

    text = _ACCOUNT.sub("(account)", redact_text(" ".join(_message(raw).split()))).strip(" .")
    text = text.replace('"', "'")
    if not text:
        return NO_REASON
    if len(text) > QUOTE_MAX:
        text = text[: QUOTE_MAX - 3].rstrip() + "..."
    return QUOTED_REASON.format(words=text)


__all__ = [
    "NO_REASON",
    "PAUSED_SENTENCES",
    "QUOTED_REASON",
    "QUOTE_MAX",
    "SENTENCES",
    "RefusalReason",
    "all_sentences",
    "classify",
    "refusal_sentence",
    "rejection_words",
]
