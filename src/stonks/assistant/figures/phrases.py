"""The words around a figure that say how it moved, when and in what unit, in
English and Greek. All patterns read folded text
(:func:`stonks.assistant.figures.words.fold`), except the currency ones."""

from __future__ import annotations

import re
from typing import Literal

from stonks.assistant.grounding import NumberMention

SaidUnit = Literal["money", "percent", "multiple", ""]

_DOWN = re.compile(
    r"\b(?:loss(?:es)?|lost|lose[sd]?|losing|down|fell|fall(?:s|en|ing)?|drop(?:s|ped|ping)?"
    r"|declin(?:e[sd]?|ing)|decreas\w+|slid|slip\w*|minus|shed|tumbl\w+|plung\w+|sank|shrank"
    r"|contract(?:ed|ion)|underperform\w*|lag(?:s|ged|ging)?|under water|took away|subtract\w*"
    r"|detract\w*|costs? (?:you|(?:the|your) (?:portfolio|book|account))|σασ (?:εχ\w+ )?κοστισ\w+|αφαιρ\w+"
    r"|ζημι\w+|απωλει\w+|πτωσ\w+|επεσ\w+|πεφτ\w+|μειω\w+|υποχωρ\w+|εχασ\w+|χαν(?:ει|ουν)|χασ(?:ω|εισ?|ουμε|ετε|ουν))\b|[↓▼🔻📉]"
)
_UP = re.compile(
    r"\b(?:up|rose|rise[sn]?|rising|gain(?:s|ed|ing)?|grew|grow(?:s|n|ing)?|increas\w+|climb\w*"
    r"|advanc(?:ed?|es|ing)|jump\w*|surg\w+|rall(?:y|ied)|added|profits?|earned|made|outperform\w*"
    r"|κερδ(?:οσ|η|ιζ\w+|ισ\w+)|προσθ\w+|ανεβ\w+|ανοδ\w+|αυξη\w+|αυξαν\w+)\b|[↑▲🔺📈]"
)
#: Words that compare. They say a direction in "3% below" and "missed by 3%", and
#: none in "below 240" or "the best is 251".
_DOWN_BY = re.compile(
    r"\b(?:negative|weaker|lower|less|worst|laggards?|below|missed|behind|αρνητικ\w+|κατω|χαμηλοτερα"
    r"|λιγοτερ\w+|χειροτερ\w+)\b"
)
_UP_BY = re.compile(
    r"\b(?:positive|plus|higher|more|best|leaders?|led|above|beat|ahead|θετικ\w+|πανω|υψηλοτερα"
    r"|περισσοτερ\w+|καλυτερ\w+)\b"
)
#: Phrases whose words name a measure and say no direction.
_NO_DIRECTION = re.compile(
    r"p&l|pnl|profits? (?:and|or|/|&) loss(?:es)?|gains? (?:and|or|/|&) loss(?:es)?|profit factor"
    r"|take[- ]profit|stop[- ]loss(?:es)?|made up|makes up|net profits?|(?:net |gross )?profit margins?"
    r"|κερδοζημι\w+|κερδ\w+ (?:και|η|/) ζημι\w+|κερδη ανα μετοχη|καθαρα κερδη|μεγιστ\w+ πτωσ\w+"
    r"|πολλαπλασιαστ\w+ κερδων"
)
#: The words right before a level: "fell to 247", "down from 249", "below 240",
#: and not "lost more than 5%".
_LEVEL = re.compile(
    r"(?:\b(?:to|at|from|into|towards?|near|below|above|(?<!more )(?<!less )than|σε|στα|στο|στισ|στη"
    r"|στην|(?<!περισσοτερο )(?<!λιγοτερο )απο)\s+"
    r"(?:(?:about|around|roughly|nearly|just|(?:more|less) than|περιπου)\s+)?|[=:→]\s*)[~≈*_(]*$"
)
_BY = re.compile(r"\b(?:by|κατα)\s[~≈*_(]*(?:(?:about|around|nearly|περιπου)\s)?$")
_EXTREME = re.compile(
    r"\b(?:highest|lowest|high|low|peak\w*|top|bottom|trough|max\w*|min(?:imum)?|best|worst|largest"
    r"|smallest|biggest|between|rang\w+|record|υψηλοτερ\w+|χαμηλοτερ\w+|μεγιστ\w+|ελαχιστ\w+|υψηλο"
    r"|χαμηλο|κορυφ\w+|μεταξυ|ευροσ|καλυτερ\w+|χειροτερ\w+)\b"
)
_SOME_TIME = re.compile(
    r"\b(?:yesterday|weeks?|months?|quarters?|years?|ago|earlier|early|late|mid|since|then|before"
    r"|previous\w*|prior|last (?:time|session)|day (?:before|after)|started?|began|first"
    r"|χθεσ|εβδομαδ\w+|μην\w*|ετοσ|ετουσ|χρον\w+|πριν|προηγουμεν\w+|περασμεν\w+|αρχ\w+|τοτε|πρωτ\w+)\b"
)
_LATEST = re.compile(
    r"\b(?:last clos(?:e|ed|ing)|latest|most recent|currently|current|right now|now|today"
    r"|τελευται\w+ (?:κλεισιμο|τιμη)|τωρα|σημερα)\b"
)
_AVERAGE = re.compile(r"\b(?:average|mean|median|typical|μεσο[συ]?|μεση[σ]?|διαμεσ\w+|τυπικ\w+)\b")
_NOT_AN_AVERAGE = re.compile(
    r"moving average|average (?:cost|price|entry|volume|win|loss)|κινητ\w+ μεσ\w+"
)
#: The person's own book or strategy, and what it is held against.
_OWN = re.compile(
    r"\b(?:your (?:portfolio|book|account)|(?:the|this) (?:portfolio|strategy|backtest)|you (?:are|made)"
    r"|(?:το|τησ|του) (?:χαρτοφυλακι\w+|στρατηγικησ?)|η στρατηγικη)\b"
)
_BENCHMARK = re.compile(
    r"\b(?:benchmark|index|market|s&p|nasdaq|buy[- ]and[- ]hold|δεικτ\w+|αγορα\w?)\b"
)
#: "lost 12,345": the figure is how much it moved, not where it went.
_MOVED_BY = re.compile(
    r"\b(?:lost|gained|made|earned|εχασ\w+|κερδισ\w+)\s+"
    r"(?:(?:you|us|about|around|roughly|nearly|only|just|σασ|περιπου|μονο)\s+)*"
    r"(?:(?:usd|eur|gbp)\s+)?[*_~≈$€£\s]*$"
)
#: "35.1 vs 28.4": the second figure is of something else.
CONTRAST = re.compile(r"\W*(?:vs|versus|against|compared (?:with|to)|than|εναντι|αντι)\b")
#: A comma or a dash between two parts of a sentence.
CLAUSE_END = re.compile(r"[,;—]|\s[-–]\s")
#: A word that starts a new part, so what follows is about the next figure.
JOINS = re.compile(r"\b(?:and|but|while|with|whereas|και|αλλα|ενω|με)\b")

_CODES = r"USD|EUR|GBP|GBX|CHF|JPY|CAD|AUD"
_MONEY_AFTER = re.compile(
    rf"[*_]*\s?(?:[$€£]|(?:{_CODES})\b|dollars?\b|euros?\b|pounds?\b|ευρώ|δολάρι)", re.I
)
_MONEY_BEFORE = re.compile(rf"(?:[$€£]|\b(?:{_CODES}))[*_]*\s?$")
_FOR_EACH = re.compile(r"[*_]*+\s?\S+\s(?:for each|for every|per dollar|για κάθε)\b", re.I)
_MONEY = re.compile(rf"[$€£]|\b(?:{_CODES})\b")
#: The last word before a figure, and the one before "you", "about" and such.
_VERB_OF_NEXT = re.compile(
    r"(?:\w+\s+)?(?:(?:you|us|me|it|about|around|roughly|nearly|another|σασ|περιπου)\b\W*)+$|\w+\W*$"
)
#: How much text after a figure may still say its direction.
_AFTER_CHARS = 40


def _blank(m: re.Match[str]) -> str:
    return " " * len(m.group(0))


def _moves(text: str) -> str:
    return _NO_DIRECTION.sub(_blank, text)


def _last_move(text: str, *, by: bool = False) -> int:
    def last(*patterns: re.Pattern[str]) -> int:
        used = patterns if by else patterns[:1]
        return max((m.start() for p in used for m in p.finditer(text)), default=-1)

    down, up = last(_DOWN, _DOWN_BY), last(_UP, _UP_BY)
    return 0 if down == up else 1 if up > down else -1


def direction_before(text: str) -> int:
    """What the words before a figure call it: a gain (1), a loss (-1) or
    neither (0). "It fell to 247" says where it went and not by how much."""
    text = _moves(text)
    if _LEVEL.search(text):
        return 0
    by = _BY.search(text) is not None
    cuts = [c.end() for c in CLAUSE_END.finditer(text)]
    found = _last_move(text[cuts[-1] :], by=by) if cuts else 0
    return found or _last_move(text, by=by)


def direction_after(text: str, *, percent: bool, up_to_next: bool = False) -> int:
    """What the words after a figure call it ("5% lower"). ``up_to_next``: the
    text ends at another figure, which has the verb before it: "a sale at
    231.40 made 184.20"."""
    if up_to_next:
        text = _VERB_OF_NEXT.sub("", text)
    return _last_move(_moves(text[:_AFTER_CHARS]), by=percent)


def says_loss(text: str) -> bool:
    text = _moves(text)
    return _DOWN.search(text) is not None or _DOWN_BY.search(text) is not None


def says_extreme(text: str) -> bool:
    return _EXTREME.search(text) is not None


def says_some_time(text: str) -> bool:
    return _SOME_TIME.search(text) is not None


def says_latest(text: str) -> bool:
    return _LATEST.search(text) is not None


def says_moved_by(text: str) -> bool:
    """Whether the words right before a figure make it a gain or a loss."""
    return _MOVED_BY.search(text) is not None


def says_average(text: str) -> bool:
    return _AVERAGE.search(_NOT_AN_AVERAGE.sub(_blank, text)) is not None


def says_own(before: str, after: str) -> bool:
    """Whether a figure is said of the person's own portfolio or strategy,
    with no word of a benchmark near it."""
    return _OWN.search(before) is not None and _BENCHMARK.search(before + after) is None


def unit_of_figure(text: str, m: NumberMention) -> SaidUnit:
    """The unit a figure is written with, from its own signs and the
    currency right before or after it."""
    if m.percent or m.bps:
        return "percent"
    if m.multiple:
        return "multiple"
    end = m.start + len(m.text)
    if _FOR_EACH.match(text, end):
        return ""  # "28.4 dollars for each dollar it earns" is a ratio
    before = text[max(0, m.start - 8) : m.start]
    money = m.currency or _MONEY_AFTER.match(text, end) or _MONEY_BEFORE.search(before)
    return "money" if money else ""


def unit_of_label(text: str) -> SaidUnit:
    """The unit a column header or a row label gives: "Return (%)"."""
    if "%" in text:
        return "percent"
    return "money" if _MONEY.search(text) else ""


__all__ = [
    "CLAUSE_END",
    "CONTRAST",
    "JOINS",
    "SaidUnit",
    "direction_after",
    "direction_before",
    "says_average",
    "says_extreme",
    "says_latest",
    "says_loss",
    "says_moved_by",
    "says_own",
    "says_some_time",
    "unit_of_figure",
    "unit_of_label",
]
