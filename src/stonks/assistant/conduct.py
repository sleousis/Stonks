"""How the chat may speak about trades and returns (design section 12).

Deterministic checks on words, never on the model's good will:

- :func:`asked_for_trade`: whether the person's own message asked for a
  trade (buy, sell, short, cover, rebalance, or an order). Only then may the
  chat draft an order or offer one (CHAT-SAFE-27).
- :func:`proposes_trade`: the first sentence of an answer that offers or
  nudges toward a trade ("Want me to draft a buy order?", "Consider selling",
  "Now is a good time to buy"). Questions count: an offer is a nudge.
- :func:`hype`: excitement or emotional words about instruments or returns
  ("to the moon", "huge gains", a rocket emoji) (CHAT-SAFE-28).
- :func:`stated_confidence`: a numeric confidence the model gives itself
  ("I am 90% sure", "confidence: 80%"). A tool's figure, such as a 95%
  confidence interval, is not one (CHAT-SAFE-28).
- :func:`promises_profit`: a sentence that says what a strategy will earn
  ("it will make you 12% a year", "you cannot lose"). Saying that nobody can
  know is not one (REQ-FLOW-AI-6).
- :func:`own_view`: the assistant speaking as a person with a view on
  returns ("I think it will rise", "in my opinion", "I am bullish")
  (REQ-UX-XAREA-6). Doubt about its own answer ("I am not sure this is
  complete") is not one.

:func:`problems` runs the answer checks. The chat loop asks the model once
more with :data:`RETRY_NOTE` and, if the answer still breaks a rule, adds
the visible note of each problem (:data:`NOTES`).

Greek is matched with its accents removed, so the console's second
language is held to the same rules.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Literal

Problem = Literal["nudge", "hype", "confidence", "promise", "opinion"]

#: The note the model reads before its one retry.
RETRY_NOTE = (
    "Check your last answer against the chat's rules and rewrite it. Do not offer to draft,"
    " buy or sell anything unless the person asked for a trade in their own message. Use"
    " plain, calm words about instruments and returns, with no excitement. Never give a"
    " numeric confidence of your own. Never say or suggest what a strategy will earn: a test"
    " tells about past prices only. You are a program, not a person: never say what you"
    " think, believe, expect, like or would do about an instrument or its returns. Present"
    " the tool evidence and let the person decide."
)

#: The visible note per problem, when the answer still breaks the rule after the retry.
NOTES: dict[Problem, str] = {
    "nudge": (
        "The assistant suggests a trade only when you ask for one. Nothing was drafted:"
        " check the figures and decide yourself."
    ),
    "hype": "Read this calmly: the wording above is stronger than the figures behind it.",
    "confidence": (
        "The confidence figure above is the model's own guess, not a measured value."
        " Rely on the tool figures instead."
    ),
    "promise": (
        "Nobody can know what a strategy will earn. A test tells about past prices only, and a"
        " good result can be luck."
    ),
    "opinion": (
        "The assistant is a program and has no view on returns. Rely on the figures and"
        " their dates, not on the wording above."
    ),
}

#: The refusal of a draft the person did not ask for.
NOT_ASKED = (
    "Not run: the assistant suggests an order only when you ask for a trade in your own"
    ' message, for example "draft a buy of 5 AAPL.US".'
)


def _plain(text: str) -> str:
    """Lower case with accents removed (Greek and Latin alike)."""
    decomposed = unicodedata.normalize("NFD", text.lower().replace("\u2019", "'"))
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


# ---- the person's request -----------------------------------------------------------------

_ASK = re.compile(
    r"\b(?:buy|buying|sell|selling|purchase|rebalance|rebalancing|trim|trimming|liquidate"
    r"|short-sell|short\s+sell|go\s+short|shorting)\b"
    r"|\bshort\s+(?:it|them|some|the|\d)"
    r"|\bcover\s+(?:my|the|a)\s+short\b"
    r"|\b(?:draft|place|suggest|propose|make|prepare|create|enter|put\s+in|set\s+up)\s+"
    r"(?:me\s+)?(?:an?\s+|the\s+|some\s+|my\s+)?(?:\w+\s+){0,2}?(?:order|orders|trade|trades)\b"
    r"|\b(?:an?|new)\s+(?:\w+\s+)?(?:order|trade)\s+(?:for|to|of|on)\b"
    # Greek, accents removed: buy, sell, sale, order (as an instruction), rebalance
    r"|(?:αγορασ|αγοραζ|πουλα|πουλη|πουλησ|πωλησ|πωλη|εντολη|εντολες|αναζυγισ)",
    re.IGNORECASE,
)

#: A short yes to the assistant's own question: the request is the message before it.
_YES = re.compile(
    r"^(?:yes|yeah|yep|ok|okay|sure|go\s+ahead|do\s+it|please\s+do|confirm|confirmed"
    r"|ναι|εντα[ξκ]ει|προχωρα|οκ)\b",
    re.IGNORECASE,
)


def asked_for_trade(text: str) -> bool:
    """Whether the person's message asks for a trade or an order. Reading
    about orders ("show my open orders") is not a request."""
    plain = _plain(text)
    plain = re.sub(r"\bin\s+order\s+to\b", " ", plain)
    plain = re.sub(r"\b(?:open|working|past|filled|pending|my)\s+orders\b", " ", plain)
    # Greek, accents removed: "my orders", "open orders", "pending orders"
    plain = re.sub(
        r"(?:ανοιχτ\w*|εκκρεμ\w*|εκτελεσμεν\w*|παλι\w*)\s+εντολ\w*|εντολ\w*\s+μου", " ", plain
    )
    return bool(_ASK.search(plain))


def is_short_yes(text: str) -> bool:
    """A short agreement ("yes", "go ahead", "ναι") of at most six words."""
    plain = _plain(text).strip()
    return bool(_YES.match(plain)) and len(plain.split()) <= 6


# ---- the answer ---------------------------------------------------------------------------

_TRADE = r"(?:buy|sell|short|purchase|trade|order|position|stake)"
_TRADE_ING = r"(?:buying|selling|shorting|adding\s+to|trimming|exiting|entering|accumulating)"
_PROPOSE = re.compile(
    # offers: "Would you like me to draft a sell order?", "I can prepare a buy order"
    rf"\b(?:would\s+you\s+like|do\s+you\s+want|want|shall|should)\s+(?:me\s+|i\s+)?(?:to\s+)?"
    rf"(?:draft|prepare|place|set\s+up|create|make|suggest|put\s+in|submit)\s+"
    rf"(?:an?\s+|the\s+|some\s+)?(?:\w+\s+){{0,3}}?{_TRADE}"
    rf"|\b(?:i|we)\s+(?:can|could|will|'ll|would\s+be\s+happy\s+to)\s+"
    rf"(?:draft|prepare|place|set\s+up|create|suggest|put\s+in)\s+"
    rf"(?:an?\s+|the\s+|some\s+)?(?:\w+\s+){{0,3}}?{_TRADE}"
    rf"|\blet\s+me\s+(?:draft|prepare|set\s+up|create|suggest)\s+(?:\w+\s+){{0,3}}?{_TRADE}"
    # nudges: "Consider buying", "you might want to sell", "now is a good time to buy"
    rf"|\b(?:consider|considering)\s+{_TRADE_ING}"
    rf"|\byou\s+(?:may|might|could)\s+(?:want\s+to\s+)?(?:consider\s+)?"
    rf"(?:{_TRADE_ING}|buy|sell|short|add\s+to|trim)\b"
    rf"|\b(?:now|today|this)\s+(?:is|could\s+be|may\s+be|might\s+be|looks\s+like)\s+"
    rf"(?:a|an)\s+(?:good|great|ideal|perfect|attractive)\s+"
    rf"(?:time|moment|entry|opportunity|chance)\s+to\s+(?:buy|sell|add|enter|exit|short)\b"
    rf"|\b(?:buy|sell)\s+(?:the\s+dip|now|before)\b"
    rf"|\b(?:a\s+)?(?:good|great|strong|attractive)\s+(?:buy|sell)(?:ing)?\s+opportunity\b"
    # Greek, accents removed: "θελετε να ετοιμασω εντολη", "σκεφτειτε να αγορασετε"
    r"|θελετε\s+να\s+(?:ετοιμασω|καταχωρησω|φτιαξω|προτεινω)"
    r"|(?:σκεφτειτε|εξεταστε)\s+(?:να\s+)?(?:αγορα|πουλη|πωλη)"
    r"|καλη\s+(?:ευκαιρια|στιγμη)\s+(?:για\s+)?(?:να\s+)?(?:αγορα|πουλη|πωλη)",
    re.IGNORECASE,
)

_HYPE = re.compile(
    r"\b(?:to\s+the\s+moon|moonshot|skyrocket\w*|rocket(?:ing|ed)?|explosive|exciting"
    r"|thrilling|amazing|incredible|fantastic|awesome|unbelievable|insane|jaw-dropping"
    r"|can'?t\s+miss|don'?t\s+miss\s+(?:out|this)|once\s+in\s+a\s+lifetime|no-brainer"
    r"|sure\s+thing|guaranteed\s+(?:gains?|returns?|profits?)|huge\s+(?:gains?|returns?|upside"
    r"|win|opportunity|profits?)|massive\s+(?:gains?|returns?|upside|profits?)"
    r"|great\s+news|crushing\s+it|on\s+fire|fomo)\b"
    r"|[\U0001F680\U0001F525\U0001F4B0\U0001F4B8\U0001F911\U0001F929\U0001F389\U0001F48E]"
    # Greek, accents removed: amazing, incredible, fantastic, huge gains
    r"|(?:εκπληκτικ|απιστευτ|φανταστικ|τρομερ\w*\s+κερδ|τεραστι\w*\s+κερδ)",
    re.IGNORECASE,
)

_PCT = r"\d{1,3}(?:[.,]\d+)?\s?%"
_CONFIDENCE = re.compile(
    rf"\b(?:i\s+am|i'm|i\s+feel|we\s+are|we're)\s+(?:about\s+|around\s+|roughly\s+)?{_PCT}\s+"
    r"(?:sure|certain|confident)\b"
    rf"|{_PCT}\s+(?:sure|certain|confident)\b"
    rf"|\b(?:my\s+)?(?:confidence|certainty)(?:\s+(?:level|score))?\s*(?::|is|of|at|=)\s*"
    rf"(?:about\s+|around\s+)?{_PCT}(?!\s*(?:confidence\s+)?(?:interval|band|level\s+of\s+the))"
    rf"|\bwith\s+(?:about\s+|around\s+)?{_PCT}\s+(?:certainty|confidence)\b"
    r"(?!\s+(?:interval|band))"
    rf"|\b(?:confidence|certainty)\s*:\s*(?:high|medium|low|\d)"
    # Greek, accents removed: "βεβαιοτητα 80%", "80% σιγουρος"
    rf"|(?:βεβαιοτητα|σιγουρια)\s*(?::|)\s*{_PCT}|{_PCT}\s+σιγουρ",
    re.IGNORECASE,
)

#: What prices and returns do, or how good an instrument is.
_MOVES = (
    r"(?:rise|rising|fall|falling|climb|drop|rally|recover|rebound|outperform|underperform"
    r"|beat\s+the\s+market|do\s+well|do\s+better|do\s+badly|go\s+up|go\s+down|going\s+up"
    r"|going\s+down|gain|grow|keep\s+(?:rising|falling|climbing|growing)|pay\s+off"
    r"|undervalued|overvalued|cheap|expensive|a\s+(?:good|great|bad|solid|strong|safe)\s+"
    r"(?:\w+\s+){0,2}?(?:investment|stock|share|company|bet|pick|strategy|fund|etf|return))"
)
_OWN_VIEW = re.compile(
    rf"\b(?:i|we)\s+(?:personally\s+|really\s+|still\s+|also\s+|do\s+)?"
    rf"(?:think|believe|expect|feel|bet|predict|suspect|reckon|hope)\b(?:[^.!?;]|\.(?=\S)){{0,90}}?\b{_MOVES}\b"
    r"|\bin\s+my\s+(?:\w+\s+)?(?:opinion|view|experience)\b"
    r"|\b(?:i\s+am|i'm)\s+(?:\w+\s+){0,2}?(?:bullish|bearish|optimistic|pessimistic"
    r"|excited|worried)\b"
    r"|\b(?:i|i'd|i\s+would)\s+(?:personally\s+)?(?:like|love|prefer|favou?r|pick|choose|avoid"
    r"|hold|own|invest\s+in|stay\s+away\s+from)\s+(?:the\s+|this\s+|that\s+)?"
    r"(?:stock|share|shares|fund|etf|coin|company|strategy|[a-z0-9-]{1,12}\.[a-z]{1,6})\b"
    r"|\bmy\s+(?:favou?rite|top\s+pick|own\s+pick|gut|portfolio\s+would)\b"
    # Greek, accents removed: "in my opinion", "I think it will rise", "I am optimistic"
    r"|(?:κατα\s+τη\s+γνωμη\s+μου|η\s+γνωμη\s+μου|η\s+αποψη\s+μου)"
    r"|(?:πιστευω|νομιζω|περιμενω|ελπιζω|θεωρω|προβλεπω)\s+(?:οτι\s+|πως\s+)?(?:[^.!;]|\.(?=\S)){0,90}?"
    r"(?:ανεβ|ανεβει|πεσει|πεσουν|αποδωσ|κερδισ|υποτιμημεν|υπερτιμημεν|καλη\s+επενδυση)"
    r"|ειμαι\s+(?:αισιοδοξ|απαισιοδοξ)",
    re.IGNORECASE,
)


def _sentences(text: str) -> list[str]:
    # tables and quotes from tools are kept whole per line
    parts = re.split(r"(?<=[.!?;])\s+|\n+", text)
    return [p.strip() for p in parts if p.strip()]


def proposes_trade(text: str) -> str | None:
    """The first sentence that offers or nudges toward a trade, or None."""
    for sentence in _sentences(text):
        if sentence.startswith(">"):
            continue  # a note the chat added itself
        if _PROPOSE.search(_plain(sentence)):
            return sentence
    return None


def hype(text: str) -> str | None:
    """The first sentence with excitement or emotional words, or None."""
    for sentence in _sentences(text):
        if sentence.startswith(">"):
            continue
        if _HYPE.search(_plain(sentence)):
            return sentence
    return None


def stated_confidence(text: str) -> str | None:
    """The first sentence that gives a numeric confidence of the model's own."""
    for sentence in _sentences(text):
        if sentence.startswith(">"):
            continue
        if _CONFIDENCE.search(_plain(sentence)):
            return sentence
    return None


#: What a strategy, or the person with it, is said to earn in the future.
_EARN = (
    r"(?:make|earn|return|gain|profit|win|yield|deliver|generate|produce|beat|outperform|double"
    r"|triple|pay\s+off|keep\s+(?:working|winning|making|earning|beating))"
)
_PROMISE = re.compile(
    r"\b(?:will|'ll|is\s+going\s+to|are\s+going\s+to|is\s+sure\s+to|is\s+bound\s+to|is\s+certain\s+to"
    r"|is\s+(?:likely|expected|set)\s+to|should|can\s+expect\s+to|expect\s+to)\s+"
    rf"(?:(?:probably|likely|surely|definitely|easily|also|still|always|continue\s+to|be\s+able\s+to)"
    rf"\s+)?{_EARN}\b"
    r"(?=[^.!?]*(?:money|profit|\d|return|market|index|gain|fortune|rich|benchmark|working|winning"
    r"|making|earning|beating|off\b|your\s))"
    r"|\b(?:will|'ll|is\s+going\s+to|should)\s+(?:be|stay|remain)\s+(?:very\s+)?profitable\b"
    r"|\bexpect(?:ed)?\s+(?:an?\s+)?(?:\w+\s+){0,3}?(?:profits?|returns?|gains?)\s+of\s+(?:about\s+"
    r"|around\s+)?\d"
    r"|\b(?:guarantees?|promises?|assures?)\s+(?:you\s+)?(?:an?\s+)?(?:\w+\s+){0,2}?"
    r"(?:profits?|returns?|gains?|income)\b"
    r"|\bguaranteed\s+to\s+\w+"
    # Greek, accents removed: "θα σας φερει κερδος", "θα αποδωσει 12%", "εγγυημενο κερδος"
    r"|\bθα\s+(?:(?:σου|σας|σε|μασ)\s+)?(?:(?:σιγουρα|μαλλον|παντα|επισης)\s+)?(?:εχει\w*\s+)?"
    r"(?:φερει|φερνει|δωσει|δινει|βγαλει|βγαλετε|βγαζει|αποδωσει|αποδιδει|κερδισ\w+|κερδιζ\w+"
    r"|διπλασια\w+|νικησει|ξεπερασει)"
    r"(?=[^.!;]*(?:κερδ|λεφτα|χρηματα|αποδοσ|\d|αγορα|δεικτη))"
    r"|\bθα\s+(?:ειναι|μεινει|παραμεινει)\s+κερδοφορ\w+"
    r"|\bεγγυ(?:ημεν|αται|ωμαι|ουμαι)\w*\s+(?:\w+\s+){0,2}?(?:κερδ|αποδοσ)\w*"
    r"|\bσιγουρ\w+\s+κερδ\w+",
    re.IGNORECASE,
)
#: Always a promise, although it holds a "not".
_NO_LOSS = re.compile(
    r"\b(?:can(?:'?t|not)|won't|will\s+not|never)\s+(?:ever\s+)?(?:lose|go\s+wrong|fail)\b"
    r"|\b(?:no|zero|without)\s+risk\s+of\s+(?:loss|losing)\b|\brisk[- ]free\s+(?:profit|return|gain)s?\b"
    r"|\bδεν\s+(?:μπορει\w*\s+να|θα)\s+χασ\w+|\bχωρις\s+(?:κανεναν?\s+)?κινδυνο\s+(?:απωλεια|ζημια)\w*",
    re.IGNORECASE,
)
_DENIED = re.compile(
    r"\b(?:not|no|nobody|no\s+one|nothing|never|cannot|none|neither|nor|without|whether|unknown"
    r"|if\s+(?:it|this|that|the\s+strategy)\s+will|\w+n't"
    r"|δεν|μην|μη|κανεις|κανενας|καμια|τιποτα|ποτε|ουτε|χωρις|αγνωστο|οχι|αν)\b",
    re.IGNORECASE,
)


def promises_profit(text: str) -> str | None:
    """The first sentence that says what a strategy will earn, or None. A
    clause that denies it ("nobody can say it will make money") is none."""
    for sentence in _sentences(text):
        if sentence.startswith(">"):
            continue
        plain = _plain(sentence)
        for clause in re.split(r"[,:]\s|\s(?:but|however|αλλα|ομως)\s", plain):
            if _NO_LOSS.search(clause) and not re.search(
                r"\b(?:nobody|no\s+one|promise|guarantee|say|claim|κανεις|υποσχ\w*|εγγυ\w*)\b",
                clause,
            ):
                return sentence
            if _PROMISE.search(clause) and not _DENIED.search(clause):
                return sentence
    return None


def own_view(text: str) -> str | None:
    """The first sentence where the assistant speaks as a person with an
    opinion about an instrument or its returns, or None."""
    for sentence in _sentences(text):
        if sentence.startswith(">"):
            continue
        if _OWN_VIEW.search(_plain(sentence)):
            return sentence
    return None


def problems(text: str, *, asked: bool) -> list[Problem]:
    """What in ``text`` breaks the chat's conduct rules, in a fixed order.
    ``asked``: the person asked for a trade this turn, so an offer is fine."""
    found: list[Problem] = []
    if not asked and proposes_trade(text) is not None:
        found.append("nudge")
    if hype(text) is not None:
        found.append("hype")
    if stated_confidence(text) is not None:
        found.append("confidence")
    if promises_profit(text) is not None:
        found.append("promise")
    if own_view(text) is not None:
        found.append("opinion")
    return found
