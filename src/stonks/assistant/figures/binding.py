"""Ties a figure of an answer to the one place in the tool data it came from
(CHAT-GRND-1, CHAT-GRND-2).

The value finds the candidates and the words around the figure choose
between them. A candidate is refused only for what the text clearly says
against it: another ticker, another measure, another unit, the wrong sign
or another day. When every candidate is refused, the nearest one is kept
with the reason, so the console can say what the data holds.
"""

from __future__ import annotations

import bisect
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal

from stonks.assistant.figures import measures
from stonks.assistant.figures.claims import Claim
from stonks.assistant.figures.dates import DaySpan
from stonks.assistant.figures.facts import TICKER_KIND, Entity, Fact
from stonks.assistant.grounding import NumberMention

Aspect = Literal["ticker", "measure", "unit", "sign", "date", "row"]

#: Rows of one figure with a day from which a rounded value needs its day.
SERIES_ROWS = 5
#: Rows of a list from which a rounded value needs its ticker.
LIST_ROWS = 10
#: The other prices of a day, which "the price" does not mean.
_DAY_RANGE = frozenset({"open", "high", "low"})


@dataclass(frozen=True)
class Mismatch:
    """What an answer says about a figure that its data does not."""

    on: Aspect
    #: What it said: a ticker, a measure, a unit, "gain", "loss" or a day.
    said: str | None = None

    def as_dict(self) -> dict[str, str]:
        return {"on": self.on, **({"said": self.said} if self.said else {})}


@dataclass(frozen=True)
class Binding:
    fact: Fact
    #: None: the figure is what the answer says it is.
    mismatch: Mismatch | None = None


@dataclass
class _Rows:
    """The values of one field over the rows of one list."""

    count: int = 0
    newest: date | None = None
    oldest: date | None = None


@dataclass
class _Held:
    """What the data holds of one ticker or named row, or of everything. Many
    facts share few measures, so a question costs the same for a long list."""

    measures: set[frozenset[str]] = field(default_factory=set[frozenset[str]])
    #: The same, by tool call.
    by_tool: dict[int, set[frozenset[str]]] = field(default_factory=dict[int, set[frozenset[str]]])
    #: The values under each key.
    values: dict[str, set[float]] = field(default_factory=dict[str, set[float]])
    #: The keys with a minus under them.
    minus: set[str] = field(default_factory=set[str])

    def add(self, fact: Fact) -> None:
        self.values.setdefault(fact.field, set()).add(fact.value)
        if fact.value < 0:
            self.minus.add(fact.field)
        if fact.measures:
            self.measures.add(fact.measures)
        if fact.measures and not fact.worded:
            self.by_tool.setdefault(fact.tool, set()).add(fact.measures)


#: One field of one list, and of one ticker when its rows are days.
_Group = tuple[int, int | None, str, str | None]


class FigureIndex:
    """The facts of a turn, ready to be looked up by value."""

    def __init__(self, facts: Iterable[Fact], user: Iterable[Fact] = ()) -> None:
        self._facts = sorted(facts, key=lambda f: f.size)
        self._sizes = [f.size for f in self._facts]
        self._user = sorted(f.size for f in user)
        self._groups: dict[_Group, _Rows] = {}
        #: Of each ticker or named row, and of everything.
        self._of: dict[Entity, _Held] = {}
        self._all = _Held()
        for fact in self._facts:
            self._all.add(fact)
            for entity in fact.entities:
                self._of.setdefault(entity, _Held()).add(fact)
            if fact.listed is not None and not fact.worded:
                self._add_row(fact)

    def _add_row(self, fact: Fact) -> None:
        rows = self._groups.setdefault(_group(fact), _Rows())
        rows.count += 1
        if fact.day is not None:
            rows.newest = max(rows.newest or fact.day, fact.day)
            rows.oldest = min(rows.oldest or fact.day, fact.day)

    # ---- public ----------------------------------------------------------------------

    def person_said(self, claim: Claim) -> bool:
        """Whether the person's own message holds the number."""
        return any(
            bisect.bisect_left(self._user, lo) < bisect.bisect_right(self._user, hi)
            for lo, hi, _ in _ranges(claim)
        )

    def denies(self, claim: Claim, bound: Binding) -> bool:
        """Whether the data itself says otherwise, so a number the person said
        first stays marked when the answer only agrees with it: "yes, you made
        5.3% on KO" over a loss of 5.3%, or a P/E of Apple that is Microsoft's.
        An amount the person chose (40 shares, a limit) is theirs to say."""
        if bound.mismatch is None or not (claim.subjects and claim.measures):
            return False
        if bound.mismatch.on == "sign":
            return bool(claim.subjects & bound.fact.entities)
        ratio = bound.fact.unit == "ratio" and bool(bound.fact.measures)
        return bound.mismatch.on == "ticker" and ratio and self._has_own(claim, bound.fact)

    def bind(self, claim: Claim) -> Binding | None:
        """The fact a figure comes from, or None when no value matches."""
        best: tuple[tuple[float, ...], Fact] | None = None
        nearest: tuple[tuple[float, ...], Fact, Mismatch] | None = None
        for fact, off in self._candidates(claim):
            against = self._against(claim, fact)
            score = self._score(claim, fact, off)
            if not against:
                if best is None or score > best[0]:
                    best = (score, fact)
            elif _one_mix_up(against) and (nearest is None or score > nearest[0]):
                nearest = (score, fact, against[0])
        if best is not None:
            return Binding(best[1])
        return Binding(nearest[1], nearest[2]) if nearest is not None else None

    def span(self, mention: NumberMention) -> Binding | None:
        """The fact that gives a length of time ("252 days"): that whole
        number, never a price or a return that rounds to it."""
        claim = Claim(mention)
        found = [
            fact
            for fact, _ in self._candidates(claim)
            if fact.unit in ("count", "any") and not fact.measures and _exact(claim, fact)
        ]
        return Binding(max(found, key=lambda f: f.tool)) if found else None

    # ---- candidates -------------------------------------------------------------------

    def _candidates(self, claim: Claim) -> list[tuple[Fact, float]]:
        out: dict[int, tuple[Fact, float]] = {}
        for lo, hi, target in _ranges(claim):
            for i in range(
                bisect.bisect_left(self._sizes, lo), bisect.bisect_right(self._sizes, hi)
            ):
                off = abs(self._sizes[i] - target) / max(abs(target), 1e-12)
                if i not in out or off < out[i][1]:
                    out[i] = (self._facts[i], off)
        return list(out.values())

    def _against(self, claim: Claim, fact: Fact) -> list[Mismatch]:
        """Everything the text says against this fact."""
        found = (
            self._ticker(claim, fact),
            self._measure(claim, fact),
            _unit(claim, fact),
            _sign(claim, fact, signed=self._signed(fact)),
            self._day(claim, fact),
            self._row(claim, fact),
        )
        return [m for m in found if m is not None]

    def _score(self, claim: Claim, fact: Fact, off: float) -> tuple[float, ...]:
        """How well a fact fits. The first difference decides."""
        shared = bool(claim.subjects & fact.entities)
        named = bool(claim.measures and fact.measures) and measures.agree(
            claim.measures, fact.measures
        )
        same = bool(claim.measures & fact.measures)
        on_day = any(_same_day(d, fact) for d in claim.days)
        return (
            not (fact.measures and _is_plain_count(claim)),
            not fact.worded,
            not fact.from_file,
            shared,
            named,
            same,
            on_day,
            _unit_said(claim) == fact.unit,
            -round(off, 9),
            fact.tool,
            fact.day.toordinal() if fact.day else 0,
            # "3.4%" in words is held as 3.4 and as 0.034: name the fraction, as tools do
            -fact.size if fact.worded else 0.0,
        )

    # ---- what can be wrong ---------------------------------------------------------------

    def _ticker(self, claim: Claim, fact: Fact) -> Mismatch | None:
        if not claim.subjects:
            return None
        for kind in {k for k, _ in claim.subjects}:
            said = sorted(name for k, name in claim.subjects if k == kind)
            held = [name for k, name in fact.entities if k == kind]
            if held:
                if any(_same_name(a, b) for a in said for b in held):
                    return None
                if claim.subject_sure or (not fact.worded and self._has_own(claim, fact)):
                    return Mismatch("ticker", said[0])
            elif fact.worded or not claim.subject_sure:
                continue
            elif kind == TICKER_KIND and self._is_of_all(claim, fact):
                return Mismatch("ticker", said[0])
        return None

    def _has_own(self, claim: Claim, fact: Fact) -> bool:
        """Whether the data holds the same figure of what the text names."""
        return any(held.values.get(fact.field, set()) - {fact.value} for held in self._own(claim))

    def _is_of_all(self, claim: Claim, fact: Fact) -> bool:
        """Whether a figure of no ticker (a total, the cash) sits next to the
        same measure of the ticker the text names."""
        if fact.ticker is not None or not fact.measures:
            return False
        return any(
            measures.agree(of_own, fact.measures)
            for held in self._own(claim)
            for of_own in held.by_tool.get(fact.tool, ())
        )

    def _own(self, claim: Claim) -> list[_Held]:
        """What the data holds of the tickers and rows the text names."""
        return [self._of[entity] for entity in claim.subjects if entity in self._of]

    def _measure(self, claim: Claim, fact: Fact) -> Mismatch | None:
        said = claim.measures
        if not measures.agree(said, _measures_of(fact)) or _other_kind(claim, fact):
            # a word for many things ("cost") is wrong only when the data
            # holds that too: a "cost" of 1,250 may be what the data calls a value
            seen = all(self._holds(m, claim) for m in said if measures.BY_ID[m].vague)
            if not seen and not _never_the_same(claim, fact):
                return None
            # "gain" is how it moved: the word that names the measure says more
            return Mismatch("measure", min(said, key=lambda m: (m == "gain", m)))
        if fact.worded:
            return None
        beside = self._beside(claim, fact)
        if beside is not None:
            return Mismatch("measure", beside)
        if claim.own and "benchmark_return" in fact.measures:
            return Mismatch("measure", "return")
        if claim.average and self._rows(fact).count > 1 and not _is_average(fact.field):
            return Mismatch("measure", "average")
        return None

    def _beside(self, claim: Claim, fact: Fact) -> str | None:
        """The measure the text names when this figure only may be it and the
        same result holds it for the same thing: a plain "price" is no average
        cost then, nor is the value of a key nobody knows."""
        said = claim.measures - {"gain"}
        if not fact.measures and "gain" in claim.measures:
            return None  # "lose more than 1.9% of the portfolio" is no share of it
        if fact.measures:
            narrower = all(measures.narrows(m, h) for m in said for h in fact.measures)
            if measures.is_signed(fact.measures) or not narrower:
                return None
        elif fact.value.is_integer() or any(measures.BY_ID[m].vague for m in said):
            return None  # a whole number of an unknown key is a count of something
        same = [self._of[e] for e in fact.entities] or [self._all]
        for m in sorted(said):
            if all(any(m in s for s in held.by_tool.get(fact.tool, ())) for held in same):
                return m
        return None

    def _holds(self, said: str, claim: Claim) -> bool:
        """Whether the data has a figure of that measure, for the ticker the
        text names when it has any of it."""
        return any(
            measures.agree((said,), of_own)
            for held in self._own(claim) or [self._all]
            for of_own in held.measures
        )

    def _rows(self, fact: Fact) -> _Rows:
        return self._groups.get(_group(fact)) or _Rows()

    def _signed(self, fact: Fact) -> bool:
        """Whether a minus is a loss: its measure says so, or no measure knows
        its key and the data has a minus under it."""
        if fact.measures:
            return measures.is_signed(fact.measures)
        return fact.field in self._all.minus

    def _day(self, claim: Claim, fact: Fact) -> Mismatch | None:
        if not (claim.days or claim.latest) or fact.day is None or fact.worded:
            return None
        rows = self._rows(fact)
        if rows.newest == rows.oldest:  # one day only: the text may mean another date
            return None
        if not claim.days:  # "last closed at"
            return None if fact.day == rows.newest else Mismatch("date")
        if any(_same_day(d, fact) for d in claim.days):
            return None
        return Mismatch("date", claim.days[0].iso(year=fact.day.year))

    def _row(self, claim: Claim, fact: Fact) -> Mismatch | None:
        """A rounded figure fits some row of any long list by chance, so the
        text must say which row it means."""
        if fact.listed is None or fact.worded or _exact(claim, fact):
            return None
        rows = self._rows(fact)
        if claim.extreme:
            return None
        if fact.day is not None and rows.newest != rows.oldest:
            # with no day it is the newest figure, and a price is the close
            newest = fact.day == rows.newest and not (fact.measures & _DAY_RANGE - claim.measures)
            placed = claim.days or claim.some_time or newest
            return None if placed or rows.count < SERIES_ROWS else Mismatch("row")
        if rows.count < LIST_ROWS or claim.subjects & fact.entities:
            return None
        return Mismatch("row")


# ---- one figure against one fact --------------------------------------------------------


def _one_mix_up(against: list[Mismatch]) -> bool:
    """Two reasons at once are a chance match and no mix-up. A wrong measure
    often has another unit too, so those two count as one."""
    return len(against) == 1 or {m.on for m in against} <= {"measure", "unit"}


def _measures_of(fact: Fact) -> frozenset[str]:
    """What a fact measures. A text that only says "lost 18.7%" says how it
    moved and not what it is."""
    return frozenset() if fact.worded and fact.measures == {"gain"} else fact.measures


def _other_kind(claim: Claim, fact: Fact) -> bool:
    """A key no measure knows still has a unit: "a P/E of 5" is not the
    ``"matched": 5`` beside it."""
    said = {measures.BY_ID[m].unit for m in claim.measures}
    if _measures_of(fact) or claim.unit or not said or "any" in said | {fact.unit}:
        return False
    return fact.unit not in said


def _never_the_same(claim: Claim, fact: Fact) -> bool:
    """Whether the words rule a figure out without a better one in the data:
    "lost 12,345" is no cash or price, and "12,345 trades" are no money."""
    if fact.worded:
        return False
    if claim.moved_by and claim.measures == {"gain"}:
        return measures.is_level(fact.measures)
    said = {measures.BY_ID[m].unit for m in claim.measures - {"gain"}}
    held = {measures.BY_ID[m].unit for m in fact.measures}
    return said == {"count"} and held == {"money"} and not claim.unit


def _is_average(key: str) -> bool:
    words = set(measures.key_words(key).split())
    return bool(words & {"avg", "average", "mean", "median", "typical"})


def _unit(claim: Claim, fact: Fact) -> Mismatch | None:
    if claim.mention.bps and fact.size == claim.mention.value and "bps" not in fact.field:
        return Mismatch("unit", "percent")  # "21 bps" is no 21.00 dollars
    if not claim.unit or fact.unit == "any":
        return None
    held = "multiple" if fact.unit == "ratio" else fact.unit
    if claim.unit == held:
        return None
    return Mismatch("unit", claim.unit)


def _is_plain_count(claim: Claim) -> bool:
    """Whether a figure is only a count of something: "the first 40" rows is
    not the profit of 40.00 in one of them."""
    named = claim.measures or claim.subject_sure or claim.unit
    return not named and claim.mention.decimals == 0 and claim.mention.scale == 1.0


def _unit_said(claim: Claim) -> str:
    return "ratio" if claim.unit == "multiple" else claim.unit


def _sign(claim: Claim, fact: Fact, *, signed: bool) -> Mismatch | None:
    """A gain written as a loss, or a loss with no word or sign for it."""
    if not fact.value:
        return None
    m = claim.mention
    said = -1 if m.negative else 1 if m.text.startswith("+") else claim.direction
    if fact.worded:  # only words that say the opposite count
        return Mismatch("sign", "gain" if said > 0 else "loss") if said * fact.moved < 0 else None
    leans = measures.leaning(fact.measures)
    if leans:  # "178 stocks advanced" when 178 declined
        return Mismatch("sign", "gain" if said > 0 else "loss") if said * leans < 0 else None
    if not signed:
        return None
    if fact.value > 0:
        return Mismatch("sign", "loss") if said < 0 else None
    if said > 0:
        return Mismatch("sign", "gain")
    if said == 0 and not claim.loss_near and measures.is_signed(claim.measures):
        return Mismatch("sign", "gain")
    return None


def _same_day(span: DaySpan, fact: Fact) -> bool:
    if fact.day is None:
        return False
    if fact.period and span.day is None and span.year is None and span.month is not None:
        return True  # "the results of October" are those of the quarter to September
    near = (-1, 0, 1) if fact.timed else (0,)  # a time may be a day off by its zone
    return any(span.holds(fact.day + timedelta(days=n)) for n in near)


def _exact(claim: Claim, fact: Fact) -> bool:
    """Whether the figure is the stored value and not a rounding of it."""
    slack = 1e-9 * max(1.0, fact.size)
    return any(abs(target - fact.size) <= slack for _, _, target in _ranges(claim))


def _ranges(claim: Claim) -> list[tuple[float, float, float]]:
    """``(low, high, target)`` of the values the figure may stand for."""
    m = claim.mention
    targets = [(abs(t), tol) for t, tol in m.targets()]
    percent = claim.unit == "percent" or (
        not claim.unit
        and bool(claim.measures)
        and all(measures.BY_ID[x].unit == "percent" for x in claim.measures)
    )
    value, tol = targets[0]
    if percent and not m.percent:  # the sign stands in the column header
        targets.append((value / 100.0, tol / 100.0))
    if claim.scale != 1.0:
        targets.append((value * claim.scale, tol * claim.scale))
    out: list[tuple[float, float, float]] = []
    for target, tol in targets:
        slack = tol + 1e-9 * max(1.0, target)
        out.append((target - slack, target + slack, target))
    return out


def _same_name(a: str, b: str) -> bool:
    """One ticker, also when a file leaves the exchange out."""
    if a == b:
        return True
    (base_a, _, venue_a), (base_b, _, venue_b) = a.partition("."), b.partition(".")
    return base_a == base_b and not (venue_a and venue_b)


def _group(fact: Fact) -> _Group:
    return fact.tool, fact.listed, fact.field, fact.ticker if fact.day else None


__all__ = ["Aspect", "Binding", "FigureIndex", "Mismatch"]
