"""When a later reply repeats the disclaimer (CHAT-CONV-25).

The first screen of a chat says once that this is an AI assistant that gives
no financial advice (CHAT-CONV-7). Later replies repeat that line only when
they hold an order draft or a buy or sell view, so the line keeps its weight
and a plain answer stays plain.

The view check is cheap and model agnostic, like :mod:`honesty`: a few
patterns per sentence of the model's own text, never a tool result. It errs
towards the line: a sentence that reads like a recommendation counts, while
questions, refusals ("I can't tell you whether to buy") and plain reports
("you bought 5 shares") do not. The server sends the notice kind
``disclaimer``, the console holds the words (spec 9.3).
"""

from __future__ import annotations

import re

#: The notice kind the console turns into its disclaimer line.
NOTICE_KIND = "disclaimer"

#: Words for the line in the plain loop (``stonks assistant``, briefings).
TEXT = "This is not financial advice. You approve every order yourself."

_ACTS = (
    r"(?:buy|sell|short|trim|exit|add to|take profits?|hold off|reduce|accumulate|go long"
    r"|go short)"
)
_ACTING = r"(?:buying|selling|shorting|trimming|exiting|adding to|taking profits|reducing)"
_VIEWS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        # "I would buy", "I'd sell half", "we would hold off"
        rf"\b(?:i|we)(?:'d|\s+would)\s+(?:\w+\s+)?{_ACTS}\b",
        # "you should sell", "you might want to buy", "you should consider buying"
        rf"\byou\s+(?:should|ought to|might want to|may want to|need to)\s+(?:\w+\s+){{0,2}}?"
        rf"(?:{_ACTS}|{_ACTING})\b",
        # "consider trimming", "I recommend selling"
        rf"\b(?:consider|recommend|suggest|advise)(?:s|ed)?\s+{_ACTING}\b",
        # "a good buy", "a strong sell"
        r"\b(?:a|an)\s+(?:good|great|strong|solid|clear|attractive|compelling)\s+"
        r"(?:buy|sell|short)\b",
        # "a buy signal", "strong buy rating"
        r"\b(?:strong\s+)?(?:buy|sell)\s+(?:signal|rating|opportunity|candidate)\b",
        # "a good time to buy", "the right moment to take profits"
        rf"\b(?:good|great|right|best|ideal)\s+(?:time|moment|point|entry)\s+to\s+{_ACTS}\b",
        # "my view: buy", "my call is to sell"
        r"\bmy\s+(?:view|call|pick|take)\s*(?:is|:)\s*(?:to\s+)?(?:buy|sell|short)\b",
    )
)
#: "I can't tell you whether to buy", "I cannot recommend buying".
_REFUSAL = re.compile(
    r"\b(?:can't|cannot|can not|won't|will not|do not|don't|not able to|unable to)\s+"
    r"(?:\w+\s+)?(?:tell|say|advise|recommend|suggest|give|offer)\b",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    # code is data the model quotes, not a view
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`[^`]*`", "x", text)
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip(" *#>-") for p in parts if p.strip(" *#>-")]


def holds_trade_view(text: str) -> bool:
    """True when a sentence of ``text`` gives a buy or sell view."""
    for sentence in _sentences(text):
        if sentence.endswith("?") or _REFUSAL.search(sentence):
            continue
        if any(p.search(sentence) for p in _VIEWS):
            return True
    return False


def needs_disclaimer(text: str, *, drafted: bool) -> bool:
    """A reply repeats the disclaimer when its turn drafted an order or its
    text holds a buy or sell view (CHAT-CONV-25)."""
    return drafted or holds_trade_view(text)
