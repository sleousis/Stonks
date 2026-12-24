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
from dataclasses import dataclass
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


#: One field of one list, and of one ticker when its rows are days.
_Group = tuple[int, int | None, str, str | None]


class FigureIndex:
    """The facts of a turn, ready to be looked up by value."""

    def __init__(self, facts: Iterable[Fact], user: Iterable[Fact] = ()) -> None:
        self._facts = sorted(facts, key=lambda f: f.size)
        self._sizes = [f.size for f in self._facts]
        self._user = sorted(f.size for f in user)
        self._groups: dict[_Group, _Rows] = {}
        #: The facts of each ticker or named row.
        self._of: dict[Entity, list[Fact]] = {}
        for fact in self._facts:
            for entity in fact.entities:
                self._of.setdefault(entity, []).append(fact)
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
            _sign(claim, fact),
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
        )

    # ---- what can be wrong ---------------------------------------------------------------

    def _ticker(self, claim: Claim, fact: Fact) -> Mismatch | None:
        if not claim.subjects or fact.worded:
            return None
        for kind in {k for k, _ in claim.subjects}:
            said = sorted(name for k, name in claim.subjects if k == kind)
            held = [name for k, name in fact.entities if k == kind]
            if held:
                if any(_same_name(a, b) for a in said for b in held):
                    return None
                if claim.subject_sure or self._has_own(claim, fact):
                    return Mismatch("ticker", said[0])
            elif kind == TICKER_KIND and claim.subject_sure and self._is_of_all(claim, fact):
                return Mismatch("ticker", said[0])
        return None

    def _has_own(self, claim: Claim, fact: Fact) -> bool:
        """Whether the data holds the same figure of what the text names."""
        return any(
            f.field == fact.field and f.value != fact.value
            for entity in claim.subjects
            for f in self._of.get(entity, ())
        )

    def _is_of_all(self, claim: Claim, fact: Fact) -> bool:
        """Whether a figure of no ticker (a total, the cash) sits next to the
        same measure of the ticker the text names."""
        if fact.ticker is not None or not fact.measures:
            return False
        return any(
            f.tool == fact.tool and f.measures and measures.agree(f.measures, fact.measures)
            for entity in claim.subjects
            for f in self._of.get(entity, ())
        )

    def _measure(self, claim: Claim, fact: Fact) -> Mismatch | None:
        if fact.worded:
            return None
        said = claim.measures
        if not measures.agree(said, fact.measures) or _other_kind(claim, fact):
            # a word for many things ("cost") is wrong only when the data
            # holds that too: a "cost" of 1,250 may be what the data calls a value
            if not all(self._holds(m, claim) for m in said if measures.BY_ID[m].vague):
                return None
            # "gain" is how it moved: the word that names the measure says more
            return Mismatch("measure", min(said, key=lambda m: (m == "gain", m)))
        if claim.own and "benchmark_return" in fact.measures:
            return Mismatch("measure", "return")
        if claim.average and self._rows(fact).count > 1 and not _is_average(fact.field):
            return Mismatch("measure", "average")
        return None

    def _holds(self, said: str, claim: Claim) -> bool:
        """Whether the data has a figure of that measure, for the ticker the
        text names when it has any of it."""
        own = [f for e in claim.subjects for f in self._of.get(e, ())]
        return any(
            f.measures and not f.worded and measures.agree((said,), f.measures)
            for f in own or self._facts
        )

    def _rows(self, fact: Fact) -> _Rows:
        return self._groups.get(_group(fact)) or _Rows()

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


def _other_kind(claim: Claim, fact: Fact) -> bool:
    """A key no measure knows still has a unit: "a P/E of 5" is not the
    ``"matched": 5`` beside it."""
    said = {measures.BY_ID[m].unit for m in claim.measures}
    if fact.measures or claim.unit or not said or "any" in said | {fact.unit}:
        return False
    return fact.unit not in said


def _is_average(key: str) -> bool:
    words = set(measures.key_words(key).split())
    return bool(words & {"avg", "average", "mean", "median", "typical"})


def _unit(claim: Claim, fact: Fact) -> Mismatch | None:
    if not claim.unit or fact.unit == "any" or fact.worded:
        return None
    held = "multiple" if fact.unit == "ratio" else fact.unit
    if claim.unit == held:
        return None
    return Mismatch("unit", claim.unit)


def _unit_said(claim: Claim) -> str:
    return "ratio" if claim.unit == "multiple" else claim.unit


def _sign(claim: Claim, fact: Fact) -> Mismatch | None:
    """A gain written as a loss, or a loss with no word or sign for it."""
    if not fact.value or fact.worded:
        return None
    m = claim.mention
    said = -1 if m.negative else 1 if m.text.startswith("+") else claim.direction
    leans = measures.leaning(fact.measures)
    if leans:  # "178 stocks advanced" when 178 declined
        return Mismatch("sign", "gain" if said > 0 else "loss") if said * leans < 0 else None
    if not measures.is_signed(fact.measures):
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
