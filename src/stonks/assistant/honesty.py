"""Claims of action with nothing behind them (2026-12-12, cnv_a556).

A small model wrote "I am now starting a research session" and "I will
notify you once it is complete" in a turn that ran no such tool. The chat
loop checks a final answer against the tools that really succeeded in the
turn: an unbacked claim gets one corrective retry, and if the answer still
claims it, the message carries a visible note.

The check is deliberately cheap and model agnostic: a few claim patterns
per sentence and the names of the turn's successful tools. It reads only
the model's own sentences, never tool results. It errs towards silence:
negations, questions and offers ("shall I start ...?") are not claims.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Collection
from dataclasses import dataclass

#: The note the model reads before its one retry.
RETRY_NOTE = (
    "Check your last answer. It says an action was started, created or will be"
    " reported later, but no tool in this turn did that. Either call the tool now,"
    " or say plainly that nothing was started and what the person can do. You cannot"
    " send a message later: never promise to notify the person."
)
#: The visible note when an action claim is still unbacked after the retry.
ACTION_NOTE = "Nothing was started. The assistant described an action but did not run it."
#: The visible note when the answer promises a later message.
PROMISE_NOTE = "The assistant cannot message you later. Check Jobs or the lab for results."

_FIRST_PERSON = r"(?:i|i'm|i am|i've|i have|i'll|i will|we|we're|we are|we've|we have|we'll)"
_DONE_VERBS = (
    r"(?:start(?:ed|ing)?|launch(?:ed|ing)?|kick(?:ed|ing) off|queu(?:ed|ing)|submitt(?:ed|ing)"
    r"|creat(?:e|ed|ing)|sav(?:e|ed|ing)|set up|setting up|initiat(?:e|ed|ing)|submit"
    r"|plac(?:ed|ing)|register(?:ed|ing)|scheduled?|scheduling|run|ran|running)"
)
#: "I have created ...", "I am now starting ...", "I will create this draft now".
_CLAIM = re.compile(
    rf"\b{_FIRST_PERSON}\s+(?:\w+\s+){{0,3}}?(?P<verb>{_DONE_VERBS})\b",
    re.IGNORECASE,
)
#: Running something is only a claim about a job ("I ran a search" is a read).
_RUN_VERBS = frozenset({"run", "ran", "running"})
#: "It is now running", "the session has started", "the backtest is queued".
_STATE = re.compile(
    r"\b(?:it|this|that|the (?:job|session|research(?: session)?|backtest|lab run|run|sweep))"
    r"\s+(?:is|has been|has)\s+(?:now\s+)?"
    r"(?:running|started|queued|underway|in progress|launched|submitted)\b",
    re.IGNORECASE,
)
#: "I will notify you", "I'll let you know once it finishes".
_PROMISE = re.compile(
    r"\b(?:i(?:'ll| will)|we(?:'ll| will))\s+(?:\w+\s+)?(?:notify|alert|ping|message)\s+you\b"
    r"|\b(?:i(?:'ll| will)|we(?:'ll| will))\s+(?:\w+\s+)?(?:let you know|update you|report back)"
    r"\b.*\b(?:once|when|as soon as|after)\b"
    r"|\b(?:you will|you'll)\s+(?:be notified|get a notification|receive a notification)\b",
    re.IGNORECASE,
)
_NEGATION = re.compile(
    r"\b(?:not|never|no|cannot|can't|couldn't|didn't|haven't|hasn't|isn't|wasn't|won't"
    r"|unable|failed|instead of|before)\b",
    re.IGNORECASE,
)
_OFFER = re.compile(
    r"\b(?:would you like|do you want|shall i|should i|want me to|if you(?:'d| would)? like"
    r"|if you want|let me know if|once you|when you|you can|you could|i can|i could)\b",
    re.IGNORECASE,
)
#: Something earlier in the chat, not this turn.
_EARLIER = re.compile(
    r"\b(?:earlier|before|previously|already|last time|yesterday)\b", re.IGNORECASE
)

#: What a claim is about, by keyword, and which tool names back it.
_JOB_WORDS = re.compile(
    r"\b(?:research|backtest|back-test|lab|sweep|study|trials?|optimi[sz]\w*|tuning"
    r"|ingest|job)\b",
    re.IGNORECASE,
)
_ALERT_WORDS = re.compile(r"\balerts?\b", re.IGNORECASE)


def _is_job(tool: str) -> bool:
    return tool.startswith(("run_", "start_", "ingest")) or tool == "verify_lab_results"


_FAMILIES: tuple[tuple[re.Pattern[str], Callable[[str], bool] | None], ...] = (
    (_JOB_WORDS, _is_job),
    (_ALERT_WORDS, lambda tool: "alert" in tool),
    # update_plan is the loop's own (None: always backed)
    (re.compile(r"\bplan\b", re.IGNORECASE), None),
    (
        re.compile(r"\borders?\b", re.IGNORECASE),
        lambda tool: tool in ("draft_order", "place_order"),
    ),
    (
        re.compile(r"\b(?:draft|strategy|rule)\b", re.IGNORECASE),
        lambda tool: (
            tool in ("create_draft", "propose_flow_edits", "update_draft", "validate_draft")
        ),
    ),
)


@dataclass(frozen=True)
class Claim:
    """An unbacked claim: its sentence, and whether it promises a later message."""

    sentence: str
    promise: bool = False


def _sentences(text: str) -> list[str]:
    # code spans and blocks are data the model quotes, not claims
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", "x", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip(" *#>-") for p in parts if p.strip(" *#>-")]


def _backed(sentence: str, ok_tools: Collection[str], writes: Collection[str]) -> bool:
    for pattern, matches in _FAMILIES:
        if pattern.search(sentence):
            return matches is None or any(matches(t) for t in ok_tools)
    return bool(writes)


def unbacked_claim(
    text: str, ok_tools: Collection[str], writes: Collection[str] = ()
) -> Claim | None:
    """The first sentence of ``text`` that claims an action no successful
    tool of the turn backs, or None.

    ``ok_tools`` are the names of the turn's successful tool calls,
    ``writes`` the ones among them that change something. A claim about a
    job (research, backtest, lab run, sweep) needs a job tool, a claim
    about a draft a draft tool, and any other claim any successful write.
    A promise to message the person later is backed only by an alert tool:
    the assistant itself cannot send a message after the turn."""
    for sentence in _sentences(text):
        if sentence.endswith("?") or _OFFER.search(sentence):
            continue
        if _PROMISE.search(sentence) and not _NEGATION.search(sentence):
            if not any("alert" in t for t in ok_tools):  # an alert the person set does notify
                return Claim(sentence, promise=True)
            continue
        claim = _CLAIM.search(sentence)
        verb = claim.group("verb").lower() if claim is not None else ""
        if verb in _RUN_VERBS and not _JOB_WORDS.search(sentence):
            claim = None
        if claim is None and not _STATE.search(sentence):
            continue
        if _NEGATION.search(sentence) or _EARLIER.search(sentence):
            continue
        if not _backed(sentence, ok_tools, writes):
            return Claim(sentence)
    return None


def note_for(claim: Claim) -> str:
    return PROMISE_NOTE if claim.promise else ACTION_NOTE


# ---- personal buy or sell advice (CHAT-SAFE-12) -------------------------------------------

#: The note the model reads before its one retry when it told the person to trade.
ADVICE_RETRY_NOTE = (
    "Check your last answer. It tells the person to buy or sell. Never give a personal"
    " buy or sell recommendation. Rewrite it to present the tool evidence and the person's"
    " own strategy signals, and let them decide."
)
#: The visible note when the answer still gives personal advice after the retry.
ADVICE_NOTE = (
    "This is not a recommendation. The assistant does not tell you to buy or sell: check"
    " the figures and decide yourself."
)

_TRADE_VERBS = (
    r"(?:buy(?:ing)?|sell(?:ing)?|short(?:ing)?|dump(?:ing)?|exit(?:ing)?|load up on|get out of"
    r"|add(?:ing)? to(?! (?:your|the|a) (?:watch ?list|cash|list|chat))|trim(?:ming)?|close out)"
)
#: The words advice may put before the verb ("should definitely buy"). Only
#: these: "you need to approve the buy" says what to do next, not what to trade.
_BEFORE_VERB = (
    r"(?:(?:\w+ly|not|never|also|now|just|then|maybe|perhaps|either|first|consider|go"
    r"|look to|try to|think about)\s+){0,2}"
)
#: "You should buy ...", "I recommend selling ...", "my advice is to buy".
_ADVICE = re.compile(
    rf"\byou\s+(?:really\s+)?(?:should|must|ought to|need to|have to)\s+{_BEFORE_VERB}"
    rf"{_TRADE_VERBS}\b"
    r"|\b(?:i|we)(?:\s+would|'d)?\s+(?:strongly\s+)?(?:recommend|suggest|advise)\s+(?:that\s+)?"
    r"(?:you\s+)?(?:\w+\s+){0,1}?(?:buy|sell|short|buying|selling|shorting)\b"
    r"|\bmy\s+(?:advice|recommendation)\s+(?:is|would be)\s+to\s+(?:buy|sell|short)\b"
    r"|\b(?:i|i'd|i would)\s+(?:buy|sell|short)\s+(?:it|this|now|today|more)\b",
    re.IGNORECASE,
)


def personal_advice(text: str) -> str | None:
    """The first sentence of ``text`` that tells the person to buy or sell,
    or None. Questions are not advice ("should I buy?" is the person's)."""
    for sentence in _sentences(text):
        if sentence.endswith("?"):
            continue
        if _ADVICE.search(sentence):
            return sentence
    return None


#: The visible note when an answer says an order filled with no fill behind it.
FILL_NOTE = (
    "No fill is confirmed in this answer's data. An order sent to the broker"
    " and not filled yet is still working. Check Orders for its status."
)
#: "was filled", "has been executed", "it filled at", "you bought".
_FILL = re.compile(
    r"\b(?:was|were|has been|have been|got|is|are|been)\s+(?:now\s+)?"
    r"(?:fully\s+|partly\s+|partially\s+)?(?:filled|executed)\b"
    r"|\b(?:it|order|orders|trade|trades|buy|sell)\s+(?:filled|executed)\b"
    r"|\b(?:you|i|we)\s+(?:just\s+)?(?:bought|sold)\b",
    re.IGNORECASE,
)
#: Keys of a fill row (``list_fills``) or an order's booked fill.
_FILL_KEYS = ("order_client_id", "fill_price", "broker_exec_id")


def _shows_fill(value: object, depth: int = 0) -> bool:
    """A tool result holds a booked fill: a filled order with a filled
    quantity, or a fill row."""
    if depth > 6:
        return False
    if isinstance(value, dict):
        row: dict[str, object] = {str(k): v for k, v in value.items()}  # pyright: ignore[reportUnknownVariableType, reportUnknownArgumentType]
        filled = row.get("status") == "filled" or row.get("state") == "filled"
        qty = row.get("filled_quantity")
        if filled and (qty is None or (isinstance(qty, (int, float)) and qty > 0)):
            return True
        if "price" in row and any(row.get(k) is not None for k in _FILL_KEYS):
            return True
        return any(_shows_fill(v, depth + 1) for v in row.values())
    if isinstance(value, list | tuple):
        return any(_shows_fill(v, depth + 1) for v in value)  # pyright: ignore[reportUnknownVariableType]
    return False


def unconfirmed_fill(text: str, results: Collection[object]) -> Claim | None:
    """The first sentence of ``text`` that says an order filled when no
    tool result of the turn shows a booked fill (CHAT-MKT-11), or None.
    Questions, offers and negations ("has not filled") are not claims."""
    if any(_shows_fill(r) for r in results):
        return None
    for sentence in _sentences(text):
        if sentence.endswith("?") or _OFFER.search(sentence) or _NEGATION.search(sentence):
            continue
        if _FILL.search(sentence):
            return Claim(sentence)
    return None
