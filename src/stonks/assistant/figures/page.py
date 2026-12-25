"""The answer as the reader sees it: every name, measure and day in it by
position, and what a claim about one figure holds."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field

from stonks.assistant.figures import measures, phrases
from stonks.assistant.figures.dates import (
    DaySpan,
    blank,
    read_months,
    read_weekdays,
    read_years,
)
from stonks.assistant.figures.facts import TICKER, TICKER_KIND, Entity
from stonks.assistant.figures.layout import Span
from stonks.assistant.figures.phrases import SaidUnit
from stonks.assistant.figures.words import fold
from stonks.assistant.grounding import NumberMention


@dataclass(frozen=True)
class Claim:
    """What the text says about one figure. Empty: it does not say."""

    mention: NumberMention
    subjects: frozenset[Entity] = frozenset()
    #: False: the ticker was named earlier and may not be meant here.
    subject_sure: bool = False
    measures: frozenset[str] = frozenset()
    unit: SaidUnit = ""
    #: +1 a gain, -1 a loss, 0 not said.
    direction: int = 0
    #: A word for a loss stands somewhere near ("The biggest falls: ...").
    loss_near: bool = False
    days: tuple[DaySpan, ...] = ()
    #: It points at a time in words the check cannot place ("last week").
    some_time: bool = False
    #: It names an end of a range ("the highest", "between").
    extreme: bool = False
    #: The figure is how much was won or lost ("lost 12,345"), not a level.
    moved_by: bool = False
    #: It says the figure is an average.
    average: bool = False
    #: It is said of the person's own portfolio or strategy.
    own: bool = False
    #: The thousands or millions a figure shares with the next one: "391.0 and
    #: 93.7 billion".
    scale: float = 1.0
    #: It says the figure is the newest one ("last closed at", "now").
    latest: bool = False


@dataclass(frozen=True)
class Subject:
    """A ticker or a named row in the text."""

    start: int
    end: int
    entities: frozenset[Entity]


@dataclass(frozen=True)
class Word:
    """The words of a measure in the text."""

    start: int
    end: int
    id: str


@dataclass(frozen=True)
class Context:
    """What a heading, a list line or a table cell says for other figures."""

    subjects: frozenset[Entity] = frozenset()
    measures: frozenset[str] = frozenset()
    days: tuple[DaySpan, ...] = ()
    loss: bool = False
    extreme: bool = False
    depth: int = 0


def within[T: (DaySpan, Subject, Word)](terms: Iterable[T], span: Span) -> list[T]:
    return [t for t in terms if span[0] <= t.start and t.end <= span[1]]


def together(subjects: Iterable[Subject]) -> frozenset[Entity]:
    return frozenset(e for s in subjects for e in s.entities)


def one_of_each(entities: frozenset[Entity]) -> bool:
    """One ticker, one portfolio: no choice between two of a kind."""
    kinds = [kind for kind, _ in entities]
    return bool(kinds) and len(kinds) == len(set(kinds))


@dataclass(frozen=True)
class Page:
    text: str
    folded: str
    mentions: Sequence[NumberMention]
    subjects: Sequence[Subject] = field(default_factory=tuple[Subject, ...])
    words: Sequence[Word] = field(default_factory=tuple[Word, ...])
    days: Sequence[DaySpan] = ()

    @classmethod
    def read(
        cls, text: str, mentions: Sequence[NumberMention], names: Names, days: Sequence[DaySpan]
    ) -> Page:
        folded = fold(text)
        subjects = names.find(text)
        written = [(d.start, d.end) for d in days]
        rest = blank(text, written)
        named = (*read_weekdays(rest), *read_months(rest), *read_years(rest))
        all_days = sorted([*days, *named], key=lambda d: d.start)
        # "sold AAPL.US at": a name stands inside the words of a measure
        plain = blank(folded, [*written, *((s.start, s.end) for s in subjects)])
        words = [Word(s, e, mid) for s, e, mid in measures.in_words(plain)]
        return cls(text, folded, mentions, subjects, words, all_days)

    def figures(self, span: Span) -> list[int]:
        """The figures that start in ``span``, by their place in ``mentions``."""
        return [i for i, m in enumerate(self.mentions) if span[0] <= m.start < span[1]]

    def said(self, span: Span) -> str:
        return self.folded[slice(*span)]

    def without_names(self, span: Span) -> str:
        """The folded text of ``span`` with every ticker and name blank."""
        start = span[0]
        names = [(s.start - start, s.end - start) for s in within(self.subjects, span)]
        return blank(self.said(span), names)

    def context(self, span: Span, depth: int = 0) -> Context:
        text = self.said(span)
        return Context(
            together(within(self.subjects, span)),
            frozenset(w.id for w in within(self.words, span)),
            tuple(within(self.days, span)),
            phrases.says_loss(text),
            phrases.says_extreme(text),
            depth,
        )

    def names_another(self, span: Span) -> bool:
        """Whether the words name something the tool data does not hold, so
        the ticker before no longer counts."""
        return _OTHER.search(self.said(span)) is not None or self.has_unknown_name(span)

    def has_unknown_name(self, span: Span) -> bool:
        """Whether a capitalised word stands there that names nothing known."""
        known = [(t.start, t.end) for t in (*self.words, *self.days, *self.subjects)]
        return any(
            not _NO_NAME.fullmatch(fold(m.group(0)))
            and not any(a < m.end() and m.start() < b for a, b in known)
            for m in _CAPITAL.finditer(self.text, *span)
        )


#: Words for something other than the ticker named before.
_OTHER = re.compile(
    r"\b(?:index|market(?! (?:cap|value))|benchmark|sector|industry|peers?|portfolio|book|account"
    r"|funds?|cash|total|overall|all positions|together|group|average|others?|rest|backtest|strategy"
    r"|universe|δεικτη\w*|αγορα|κλαδο\w*|χαρτοφυλακι\w*|συνολ\w*|μετρητα|στρατηγικη)\b"
)
_CAPITAL = re.compile(r"\b[A-ZΑ-ΩΆΈΉΊΌΎΏ][\w&'-]+")
#: Capitalised words that name no company, folded.
_NO_NAME = re.compile(
    r"(?:the|its?|it's|this|that|these|those|an?|and|but|on|in|at|with|over|for|from|since|also"
    r"|meanwhile|today|yesterday|your?|my|our|compared|versus|both|here|now|then|so|as|of|by|to|is"
    r"|pe?|e|eps|roe|roa|usd|eur|gbp|gbx|chf|jpy|cad|aud|nzd|sek|nok|dkk|pln|hkd|sgd|ytd|etf|cagr|sharpe|sortino|beta|live|paper|q[1-4]"
    r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day|prices?|closed?|returns?|market|value|volume"
    r"|dividend|yield|change|profit|loss"
    r"|η|οι?|τον?|τα|την?|τησ|τισ|τουσ?|των|στ(?:η|ην|ο|ον|α|ισ|ουσ)|σασ|και|αλλα|ενω|απο|με|για"
    r"|εχ(?:ει|ουν)|ειναι)(?:'s)?"
)


class Names:
    """The names an answer may use for what the tool data is about."""

    def __init__(self, *known: Mapping[str, Iterable[Entity]]) -> None:
        self._known: dict[str, frozenset[Entity]] = {}
        #: "This month" in a result is "this month" in a sentence, "Energy" "energy".
        self._any_case: dict[str, frozenset[Entity]] = {}
        for name, entities in ((n, e) for k in known for n, e in k.items()):
            held = self._known.get(name, frozenset()) | frozenset(entities)
            self._known[name] = held
            if all(kind != TICKER_KIND for kind, _ in held) and not _A_WORD.fullmatch(name):
                self._any_case[name.lower()] = held
        # a code that is also a word ("ALL", "IT") counts only with its exchange
        self._names = _one_of(n for n in self._known if not _A_WORD.fullmatch(n))
        self._phrases = _one_of(self._any_case)

    def find(self, text: str) -> list[Subject]:
        found: list[Subject] = []
        # a code with an exchange names its ticker even when no tool read it
        for m in _TICKER.finditer(text):
            held = self._known.get(m[0]) or frozenset({(TICKER_KIND, m[0])})
            found.append(Subject(m.start(), m.end(), held))
        lowered = text.lower()
        for pattern, names, source in (
            (self._names, self._known, text),
            (self._phrases, self._any_case, lowered if len(lowered) == len(text) else ""),
        ):
            for m in pattern.finditer(source) if pattern else ():
                if any(m.start() < f.end and f.start < m.end() for f in found):
                    continue
                # one lower case word may be only a word: it needs what it is a name
                # of ("the momentum strategy") or a second name of its kind
                alone = pattern is self._phrases and " " not in m[0]
                alone = alone and not _KIND_AFTER.match(lowered, m.end())
                if not alone or _of_one_list(names[m[0]], found):
                    found.append(Subject(m.start(), m.end(), names[m[0]]))
        return sorted(found, key=lambda s: s.start)

    def numbered(self, text: str) -> list[Span]:
        """Where the text says a name with a digit in it: "3M", "S&P 500 ETF"."""
        return [
            (s.start, s.end)
            for s in self.find(text)
            if any(c.isdigit() for c in text[s.start : s.end])
        ]


def _of_one_list(entities: frozenset[Entity], found: Iterable[Subject]) -> bool:
    kinds = {kind for kind, _ in entities}
    return any(kind in kinds for s in found for kind, _ in s.entities)


#: Codes that are also words or measures.
_A_WORD = re.compile(
    r"(?i:it|ai|on|or|so|all|now|are|be|can|go|has|he|you|us|eu|uk|am|pm|an|at|pe|pb|ps|ev|roe|eps"
    r"|low|high|open|cost|real|fast|key|well|one|two)"
)
_KIND_AFTER = re.compile(r"\s(?:strategy|portfolio|book|account|screen|sector)\b")
_TICKER = re.compile(rf"(?<![\w.]){TICKER.pattern}(?!\w)")


def _one_of(names: Iterable[str]) -> re.Pattern[str] | None:
    escaped = [re.escape(n) for n in sorted(names, key=len, reverse=True)]
    return re.compile(rf"(?<![\w.])(?:{'|'.join(escaped)})(?!\w)") if escaped else None


__all__ = [
    "Claim",
    "Context",
    "Names",
    "Page",
    "Subject",
    "Word",
    "one_of_each",
    "together",
    "within",
]
