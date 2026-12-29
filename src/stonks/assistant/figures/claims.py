"""What an answer says about each of its figures (CHAT-GRND-1, CHAT-GRND-2).

For every number the reader finds the ticker or named row, the measure, the
unit, the direction and the day the text gives it, in prose, lists, tables
and Greek. It reads only words near the figure and says nothing when they
are not clear: a check that guesses marks true figures as wrong.

Where the words of a figure stand:

- before it, back to the figure or the sentence before ("AAPL closed at");
- right after it, up to a comma or a joining word ("28.4 for AAPL");
- in a table, its column header and its row (:mod:`.tables`);
- in a list or under a heading, the line above it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field

from stonks.assistant.figures import measures, phrases
from stonks.assistant.figures.dates import DaySpan
from stonks.assistant.figures.facts import TICKER_KIND, Entity
from stonks.assistant.figures.layout import (
    Span,
    depth_of,
    leads_a_list,
    lines_of,
    sentences,
    table_rows,
)
from stonks.assistant.figures.page import (
    Claim,
    Context,
    Names,
    Page,
    Subject,
    Word,
    one_of_each,
    together,
    within,
)
from stonks.assistant.figures.tables import read_table
from stonks.assistant.grounding import NumberMention

#: The words after a figure that belong to it end here, or after this many letters.
_AFTER_END = re.compile(
    r"[,;:|\n\[\]]|[.!?](?=\s|$)|\s[-–—]\s|→"
    r"|\b(?:and|but|while|whereas|with|plus|versus|vs|than|against|compared|from|to|at|when|which|και|αλλα|ενω"
    r"|με|απο|εναντι|σε|στα|οταν)\b"
)
_AFTER_CHARS = 70
_FROM_THE = re.compile(r"(?:from|at|απο)\s+(?:(?:the|την?|τον?|τισ|τα)\s+)?")
#: "3,120.55 in cash" in Greek: the same word also means "to".
_IN_THE = re.compile(r"σε\s+")
#: "22.6% is in KO": the name right after a figure, once an "and" is past the last one.
_RIGHT_AT = re.compile(
    r"[*_`)\s]*(?:(?:is|are|ειναι)\s+)?(?:in|on|of|for|στην?|στον?|στο|στα|τησ|του|για)\s+"
    r"(?:(?:the|την?|τον?|το)\s+)?"
)
_NEXT_PART = re.compile(r"\b(?:and|while|whereas|but|και|ενω|αλλα)\b")
_AND = re.compile(r"\s*(?:(?:and|or|to|και|η|εωσ)\s|[-–])\s*[$€£]?")
_CLOSERS = re.compile(r"[*_`)]*\s*")
#: "(605.02) on AAPL": the bracket ends, and its name follows a small word.
_ON_A_NAME = re.compile(r"[*_`%\s]*\)[*_`\s]*(?:on|in|of|for|at|στ\w+|σε|για|τησ|του)\s")
#: Nothing but an opening bracket up to the next figure.
_OPENS = re.compile(r"[*_`\s]*(?:\b(?:usd|eur|gbp)\b\s*)?\([~≈*_\s]*")
#: "26 shares": the noun right after a count.
_SHARES = re.compile(
    r"\W*(?:(?:more|whole|new|common|ordinary|κοινεσ)\s+)?(?:shares|units|contracts|μετοχεσ|μετοχων"
    r"|τεμαχια)\b"
)
#: "812.40 EUR in cash": the cash is of the whole portfolio.
_IN_CASH = re.compile(
    r"\W*(?:(?:usd|eur|gbp|dollars?|euros?|ευρω|δολαρια)\W+)?(?:(?:in|of|is|σε|ειναι)\s+)?(?:cash|μετρητ\w+)\b"
)
#: "28.4x earnings": what a multiple is a multiple of.
_MULTIPLE_OF = (("earnings", "pe"), ("sales", "ps"), ("book", "pb"), ("κερδη", "pe"))
#: A day that starts or ends a period is not the day of the figure.
_PERIOD_DAY = re.compile(
    r"\b(?:since|from|between|until|through|by|after|before|to|and|as of|as at|απο|μεχρι|εωσ|μεταξυ"
    r"|μετα|με ημερομηνια)\s+(?:(?:the|την|τισ|τη|το)\s+)?$|[-–\u2014]\s*$"
)
#: "Its", "it", "the stock": the ticker of the sentence before.
_PRONOUN = re.compile(
    r"\W*(?:its?|it's|the (?:stock|shares?|company|name)|they|their|these|this (?:stock|company)"
    r"|η μετοχη|η εταιρεια|τησ|αυτη)\b"
)
#: Nothing but small words: "P/E: AAPL 28.4, MSFT 35.1" goes on with its measure.
_NO_WORDS = re.compile(r"(?:[\W_]|\b(?:and|or|at|is|of|the|has|for|και|η|τησ|εχει)\b)*")
_LIST_JOIN = re.compile(r"[\s,&/*_()]*(?:\b(?:and|or|και|η)\b[\s*_]*)?")
_FIGURE_JOIN = re.compile(
    r"[\s,&/*_%$€£]*(?:\b(?:usd|eur|gbp)\b\s*)?,?\s*(?:\b(?:and|or|και|η)\b[\s$€£*_]*)?"
)


def read_claims(
    text: str, mentions: Sequence[NumberMention], names: Names, days: Sequence[DaySpan]
) -> list[Claim]:
    """What ``text`` says about each of ``mentions``, in the same order."""
    return read_page(Page.read(text, mentions, names, days))


def read_page(page: Page) -> list[Claim]:
    """The same for a text whose names and measures are found already."""
    return _Reader(page).read()


@dataclass(frozen=True)
class _Figure:
    """One figure of a sentence and the text that may speak about it."""

    mention: NumberMention
    #: From the figure or the sentence before up to it.
    before: Span
    #: The words right after it.
    after: Span
    #: From the start of the sentence to the end of ``after``.
    sentence: Span
    #: Where the figure or the sentence before ends.
    since: int
    #: Where the next figure of the sentence starts.
    following: int | None = None
    #: The figure after it that gives its unit too: "14 and 9%", "391 and 94 billion".
    like: NumberMention | None = None
    #: The ticker "A and B are 1 and 2" gives it.
    in_order: frozenset[Entity] | None = None


@dataclass
class _Said:
    """What the sentence has said so far."""

    loss: bool
    subjects: frozenset[Entity] = frozenset()
    sure: bool = False
    measures: frozenset[str] = frozenset()
    #: How the figure before is written: a list goes on only in one form.
    form: tuple[str, bool] | None = None
    #: Terms after a figure that belong to it, and where its words end.
    used: set[int] = field(default_factory=set[int])
    moved_until: int = 0


class _Reader:
    def __init__(self, page: Page) -> None:
        self._p = page
        self._claims: dict[int, Claim] = {}
        self._scopes: list[Context] = []
        #: The tickers the sentence before named.
        self._previous: frozenset[Entity] = frozenset()

    def read(self) -> list[Claim]:
        text = self._p.text
        lines = lines_of(text)
        at = 0
        while at < len(lines):
            stop = table_rows(text, lines, at)
            if stop > at:
                self._claims |= read_table(self._p, lines[at], lines[at + 2 : stop], self._scopes)
                self._previous = frozenset()
                at = stop
            else:
                self._line(lines[at])
                at += 1
        return [self._claims.get(i, Claim(m)) for i, m in enumerate(self._p.mentions)]

    def _line(self, span: Span) -> None:
        line = self._p.text[slice(*span)]
        if not line.strip():
            return
        depth, words = depth_of(line)
        self._scopes = [s for s in self._scopes if s.depth < depth]
        if depth < -1:
            self._previous = frozenset()  # a heading starts a new subject
        inside = span[0] + words, span[1]
        numbers = [(m.start, m.start + len(m.text)) for m in self._p.mentions]
        for sentence in sentences(self._p.text, inside, numbers):
            self._sentence(sentence)
        if leads_a_list(line, depth):
            self._scopes.append(self._p.context(inside, depth))

    # ---- one sentence ------------------------------------------------------------------

    def _sentence(self, span: Span) -> None:
        said = _Said(loss=self._p.context(span).loss or any(s.loss for s in self._scopes))
        for i, figure in self._figures(span):
            self._claims[i] = self._claim(figure, said)
        named = within(self._p.subjects, span)
        if named:
            self._previous = together(named)

    def _figures(self, span: Span) -> list[tuple[int, _Figure]]:
        p = self._p
        inside = p.figures(span)
        order = self._in_order(inside, span)
        afters = self._afters(inside, span[1])
        out: list[tuple[int, _Figure]] = []
        at = since = span[0]
        for n, i in enumerate(inside):
            m, after = p.mentions[i], afters[n]
            following = p.mentions[inside[n + 1]].start if n + 1 < len(inside) else None
            sentence = span[0], max(after[1], m.start)
            figure = _Figure(
                m,
                (at, m.start),
                after,
                sentence,
                since,
                following,
                self._shares_unit(m, inside[n + 1 : n + 2]),
                order.get(i),
            )
            out.append((i, figure))
            since = m.start + len(m.text)
            # up to a comma or an "and" the words after a figure are its own
            at = after[1] if following and after[1] < following else since
        return out

    def _shares_unit(self, m: NumberMention, following: Sequence[int]) -> NumberMention | None:
        """The next figure when only an "and" stands between the two and the
        unit is written once, after both."""
        after = self._p.mentions[following[0]] if following else None
        if after is None or m.scale != 1.0 or m.percent or m.multiple:
            return None
        gap = self._p.folded[m.start + len(m.text) : after.start]
        same = after.percent or after.scale != 1.0
        return after if same and _AND.fullmatch(gap) else None

    def _afters(self, inside: Sequence[int], end: int) -> list[Span]:
        """The words right after each figure that belong to it."""
        p = self._p
        out: list[Span] = []
        limit = end
        for i in reversed(inside):
            m = p.mentions[i]
            start = m.start + len(m.text)
            if out and _OPENS.fullmatch(p.folded, start, limit):
                out.append(out[-1])  # "605.02 (10.2%) on AAPL": both are of AAPL
            else:
                out.append(self._after(start, limit))
            limit = m.start
        return out[::-1]

    def _after(self, start: int, end: int) -> Span:
        folded = self._p.folded
        lead = _CLOSERS.match(folded, start)
        at = lead.end() if lead else start
        if folded.startswith("(", at):  # "28.4 (AAPL)"
            close = folded.find(")", at, end)
            return (at + 1, close) if close > 0 else (start, start)
        limit = min(end, start + _AFTER_CHARS)
        stop = next(
            (c.start() for c in _AFTER_END.finditer(folded, start, limit) if not self._goes_on(c)),
            limit,
        )
        opened = folded.rfind("(", start, stop)
        if opened > folded.rfind(")", start, stop):
            stop = opened  # "181 each (cost basis 1,810)": of the next figure
            closed = ")" in folded[start:at] and not _ON_A_NAME.match(folded, start)
            if closed:  # "Apple (28.4) trails Microsoft (35.1)": each has the name before it
                return start, start
        return start, stop

    def _goes_on(self, cut: re.Match[str]) -> bool:
        """Whether a "from" is followed by a name, "6.76 USD from AAPL.US", or
        a Greek "in" by a measure: "38,45 $ σε προμήθειες"."""
        p = self._p
        name = _FROM_THE.match(p.folded, cut.start())
        if name is not None:
            return any(s.start == name.end() for s in p.subjects)
        what = _IN_THE.match(p.folded, cut.start())
        return what is not None and any(w.start == what.end() for w in p.words)

    def _claim(self, f: _Figure, said: _Said) -> Claim:
        p, m = self._p, f.mention
        around = p.said(f.before) + " " + p.said(f.after)
        subjects, sure = (f.in_order, True) if f.in_order else self._subjects(f, said)
        held = self._measures(f, said, has_subject=bool(subjects))
        direction = self._direction(f, said)
        if direction and not held & measures.SIDED:
            held |= {"gain"}
        days, some_time = self._days(f, said)
        scope = self._scopes[-1] if self._scopes else Context()
        if not phrases.CONTRAST.match(p.folded, *f.before):
            said.subjects, said.sure = subjects, sure
        said.measures, said.form = held, _form(p.text, m)
        return Claim(
            m,
            subjects,
            sure,
            held,
            phrases.unit_of_figure(p.text, m) or ("percent" if f.like and f.like.percent else ""),
            direction,
            scale=f.like.scale if f.like else 1.0,
            loss_near=said.loss,
            days=days or scope.days,
            some_time=some_time or phrases.says_some_time(around),
            extreme=phrases.says_extreme(p.said(f.sentence))
            or any(s.extreme for s in self._scopes),
            moved_by=phrases.says_moved_by(p.said(f.before)),
            average=phrases.says_average(p.said(f.before)),
            own=not subjects and phrases.says_own(p.said(f.before), p.said(f.after)),
            latest=phrases.says_latest(around),
        )

    # ---- the ticker --------------------------------------------------------------------

    def _subjects(self, f: _Figure, said: _Said) -> tuple[frozenset[Entity], bool]:
        """The tickers or rows a figure is about, and whether that is sure."""
        p = self._p
        before = [s for s in within(p.subjects, f.before) if s.start not in said.used]
        behind = within(p.subjects, f.after)
        if before and not (behind and self._is_next(f, before[-1], behind[0])):
            return together(before), True
        if behind:
            said.used.update(s.start for s in behind)
            return together(behind), True
        if p.names_another(f.before) or phrases.CONTRAST.match(p.folded, *f.before):
            return frozenset(), False
        if p.has_unknown_name(f.after):
            return frozenset(), False  # "down 159.75 on Coke"
        subjects, sure = self._carried(f, said)
        if _IN_CASH.match(p.folded, f.mention.start + len(f.mention.text)):
            subjects = frozenset(e for e in subjects if e[0] != TICKER_KIND)
        return subjects, sure

    def _is_next(self, f: _Figure, before: Subject, behind: Subject) -> bool:
        """Whether a figure goes with the name right after it: "AAPL is the
        largest and 22.6% is in KO"."""
        folded, end = self._p.folded, f.mention.start + len(f.mention.text)
        return (
            _RIGHT_AT.fullmatch(folded, end, behind.start) is not None
            and _NEXT_PART.search(folded, before.end, f.mention.start) is not None
        )

    def _carried(self, f: _Figure, said: _Said) -> tuple[frozenset[Entity], bool]:
        """The tickers or rows named for the figure before, in the lines above
        or in the sentence before."""
        if said.form is not None:
            if ";" in self._p.folded[f.since : f.mention.start] and self._named_two(f):
                return frozenset(), False  # "391 at A and 245 at B; profits were 94 and 88"
            return said.subjects, said.sure
        scope = next((s.subjects for s in reversed(self._scopes) if s.subjects), frozenset())
        if scope:
            return scope, one_of_each(scope)
        pronoun = _PRONOUN.match(self._p.folded, f.sentence[0], f.before[1]) is not None
        return self._previous, pronoun and one_of_each(self._previous)

    def _named_two(self, f: _Figure) -> bool:
        """Whether the sentence has named two of a kind before a figure."""
        named = together(within(self._p.subjects, (f.sentence[0], f.mention.start)))
        return bool(named) and not one_of_each(named)

    def _in_order(self, inside: Sequence[int], span: Span) -> dict[int, frozenset[Entity]]:
        """ "A and B are 1 and 2": two or more names in a row and as many
        figures in a row belong to each other in order."""
        p = self._p
        subjects = within(p.subjects, span)
        names = _runs([(s.start, s.end) for s in subjects], p.folded, _LIST_JOIN)
        spans = [
            (p.mentions[i].start, p.mentions[i].start + len(p.mentions[i].text)) for i in inside
        ]
        if len(names) != 1:
            return {}
        return {
            inside[figure]: subjects[name].entities
            for run in _runs(spans, p.folded, _FIGURE_JOIN)
            if len(run) == len(names[0])
            for figure, name in zip(run, names[0], strict=True)
        }

    # ---- the measure ---------------------------------------------------------------------

    def _measures(self, f: _Figure, said: _Said, *, has_subject: bool) -> frozenset[str]:
        p = self._p
        found = self._last_clause(f, said)
        after = p.without_names(f.after)
        if f.mention.multiple:
            for word, measure in _MULTIPLE_OF:
                if re.match(rf"\W*(?:τα )?{word}", after):
                    return found | {measure}
        behind = [w for w in within(p.words, f.after) if self._is_nearer(f, w)]
        if behind and (not found or behind[0].start - f.after[0] <= 2):
            said.used.add(behind[0].start)  # "a 28.4 P/E"
            found |= {behind[0].id}
        if _SHARES.match(after) and not f.mention.currency:
            found |= {"quantity"}
        if found:
            return found
        # a list goes on: "P/E: AAPL 28.4, MSFT 35.1"
        if not _NO_WORDS.fullmatch(p.without_names((f.since, f.before[1]))):
            return frozenset()
        if said.form is not None:
            return said.measures if said.form == _form(p.text, f.mention) else frozenset()
        return next((s.measures for s in reversed(self._scopes) if s.measures), frozenset())

    @staticmethod
    def _is_nearer(f: _Figure, word: Word) -> bool:
        """Whether a word between two figures belongs to the first one. With
        no comma and no "and" between them the nearer one has it: "the 250
        call costs 8.40" gives 8.40 the cost."""
        if f.following is None or f.after[1] < f.following:
            return True
        return word.start - f.after[0] < f.following - word.end

    def _last_clause(self, f: _Figure, said: _Said) -> frozenset[str]:
        """The measures of the last clause before a figure that names one."""
        p, span = self._p, f.before
        first = phrases.CLAUSE_END.search(p.folded, *span)
        if said.form and first and not phrases.JOINS.search(p.folded, span[0], first.start()):
            span = first.start(), span[1]  # "450.2 at the close, ...": of the figure before
        words = [w for w in within(p.words, span) if w.start not in said.used]
        if not words:
            return frozenset()
        cuts = [c.start() for c in phrases.CLAUSE_END.finditer(p.folded, *span)]
        since = max((c for c in cuts if c < words[-1].start), default=span[0])
        return frozenset(w.id for w in words if w.start >= since)

    # ---- the direction and the day ----------------------------------------------------------

    def _direction(self, f: _Figure, said: _Said) -> int:
        percent = f.mention.percent
        fresh = max(f.before[0], said.moved_until), f.before[1]
        before = phrases.direction_before(self._p.said(fresh))
        if before:
            return before
        touching = f.following is not None and f.after[1] >= f.following
        after = phrases.direction_after(self._p.said(f.after), percent=percent, up_to_next=touching)
        if after:
            said.moved_until = f.after[1]  # "312 rose and 178 fell"
        return after

    def _days(self, f: _Figure, said: _Said) -> tuple[tuple[DaySpan, ...], bool]:
        """The day of a figure, and whether other words point at a time."""
        p = self._p
        before = [d for d in within(p.days, f.before) if d.start not in said.used]
        behind = [] if before else within(p.days, f.after)
        said.used.update(d.start for d in behind)
        if len(behind) > 1:  # "(8-14 December)"
            return (), True
        for day in before[-1:] or behind:
            if _PERIOD_DAY.search(p.folded, max(0, day.start - 24), day.start):
                return (), True
            return (day,), len(before) > 1
        return (), False


def _form(text: str, m: NumberMention) -> tuple[str, bool]:
    """How a figure is written: its unit, and whether it has a sign."""
    return phrases.unit_of_figure(text, m), m.text[0] in "+-−"


def _runs(spans: Sequence[Span], folded: str, join: re.Pattern[str]) -> list[list[int]]:
    """Two or more terms with nothing but a separator between them, by place."""
    out: list[list[int]] = [[]]
    for n, (start, _) in enumerate(spans):
        if out[-1] and not join.fullmatch(folded, spans[n - 1][1], start):
            out.append([])
        out[-1].append(n)
    return [run for run in out if len(run) > 1]


__all__ = ["Claim", "Names", "read_claims", "read_page"]
