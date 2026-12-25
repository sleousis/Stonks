"""Days an answer writes out, in English and Greek (CHAT-GRND-10).

A day with its year says exactly one day. A day without a year ("14
December", "Dec 14") or a month alone says less, so it is compared by the
parts it has. The numbers inside a written day are never figures.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

from stonks.assistant.figures.words import fold

_EN = [
    "january",
    "february",
    "march",
    "april",
    "may",
    "june",
    "july",
    "august",
    "september",
    "october",
    "november",
    "december",
]
#: Greek months, folded: the short form and how the long one goes on
#: ("Δεκ.", "Δεκέμβριος", "Δεκεμβρίου").
_EL = (
    ("ιαν", r"ουαρι\w*"),
    ("φεβ", r"ρουαρι\w*"),
    ("μαρ", r"τι\w*"),
    ("απρ", r"ιλι\w*"),
    ("μαι", r"οσ|ου|ο"),
    ("ιουν", r"ι\w*"),
    ("ιουλ", r"ι\w*"),
    ("αυγ", r"ουστ\w*"),
    ("σεπ", r"τεμβρι\w*|τ\."),
    ("οκτ", r"ωβρι\w*"),
    ("νοε", r"μβρι\w*"),
    ("δεκ", r"εμβρι\w*"),
)

# a full stop belongs to a short form only, after a full name it ends the sentence
_EN_MONTH = r"(?:" + "|".join(rf"{m}|{m[:3]}\.?" for m in _EN if m != "may") + r"|may|sept\.?)"
_EL_MONTH = r"(?:" + "|".join(rf"{short}(?:{rest}|\.)?" for short, rest in _EL) + r")"
_MONTH = rf"(?:{_EN_MONTH}|{_EL_MONTH})(?!\w)"
_DAY = r"(?P<d>\d{1,2})(?:st|nd|rd|th|η|ησ)?"
_YEAR = r"(?P<y>(?:19|20)\d{2})"

_WEEKDAYS = {
    word: n
    for names in (
        ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"),
        ("δευτερα", "τριτη", "τεταρτη", "πεμπτη", "παρασκευη", "σαββατο", "κυριακη"),
    )
    for n, word in enumerate(names)
}
_WEEKDAY = re.compile(rf"\b(?:{'|'.join(_WEEKDAYS)})\b")

_YEAR_ALONE = re.compile(
    rf"(?:\b(?:in|fiscal(?: year)?|fy|year|during|for|το|του|χρηση)[ -]?|\|\s*[*_]*|^[ \t]*[*_]*)"
    rf"{_YEAR}(?![\w%/–-]|[.,]\d)",
    re.M,
)

#: "in November", "| Οκτώβριος |": never "may" or "march" as a word.
_MONTH_ALONE = re.compile(
    rf"(?:\b(?:in|for|of|during|since|from|until|by|to|τον?|του|απο|μεχρι)\s+|\|\s*[*_]*)"
    rf"(?P<mon>{'|'.join(_EN)}|{'|'.join(f'{short}(?:{rest})' for short, rest in _EL)})(?!\w)"
)

#: Longest forms first: a span is read once.
_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(?P<y>\d{4})-(?P<m>\d{2})-(?P<d>\d{2})(?!\d)"),
    re.compile(rf"(?<![\w.,]){_DAY}\s+(?P<mon>{_MONTH})(?:,?\s+{_YEAR})\b"),
    re.compile(rf"(?<!\w)(?P<mon>{_EN_MONTH})\s+{_DAY},?\s+{_YEAR}\b"),
    re.compile(rf"(?<!\w)(?P<mon>{_MONTH})\s+{_YEAR}\b"),
    re.compile(rf"(?<![\w.,/-]){_DAY}\s+(?P<mon>{_MONTH})(?!\w)"),
    re.compile(rf"(?<!\w)(?P<mon>{_EN_MONTH})\s+{_DAY}(?![\w%]|[.,]\d)"),
)
#: The first day of a range before its last one, and the last one after a dash.
_DAY_BEFORE = re.compile(
    r"(?<![\w.,$€£-])(?P<d>\d{1,2})\s*(?:[-–—]|\b(?:and|to|until|through|και|εωσ|μεχρι|με)\b)\s*$"
)
_DAY_AFTER = re.compile(r"[-–—](?P<d>\d{1,2})(?![\w%-]|[.,]\d)")


@dataclass(frozen=True)
class DaySpan:
    """A written day at ``start`` to ``end``. ``None``: the text leaves it out."""

    start: int
    end: int
    year: int | None = None
    month: int | None = None
    day: int | None = None
    #: 0 is Monday: "on Friday" names a day of the week only.
    weekday: int | None = None

    @property
    def exact(self) -> date | None:
        """The day, when the text gives its year too."""
        if self.year is None or self.month is None or self.day is None:
            return None
        return date(self.year, self.month, self.day)

    def holds(self, day: date) -> bool:
        """Whether ``day`` is one this text may mean."""
        return (
            (self.year is None or self.year in self._years_of(day))
            and (self.month is None or self.month == day.month)
            and (self.day is None or self.day == day.day)
            and (self.weekday is None or self.weekday == day.weekday())
        )

    def _years_of(self, day: date) -> tuple[int, ...]:
        """The years a row of ``day`` may be called: accounts that end in
        spring are often the year before."""
        return (day.year, day.year - 1) if self.month is None and day.month <= 4 else (day.year,)

    def iso(self, *, year: int) -> str | None:
        """The day or the month the text says, in ``year`` when it gives
        none: ``2026-12-14``, ``2026-12``, ``2026``. None for a day of the week."""
        if self.month is None:
            return str(self.year) if self.year else None
        day = f"-{self.day:02d}" if self.day else ""
        return f"{self.year or year:04d}-{self.month:02d}{day}"


def _month(name: str) -> int | None:
    stem = name.rstrip(".")[:3]
    for i, m in enumerate(_EN):
        if m[:3] == stem:
            return i + 1
    for i, (short, _) in enumerate(_EL):
        if name.startswith(short):
            return i + 1
    return None


def read_days(text: str) -> list[DaySpan]:
    """Every written day in ``text``, in order, never overlapping."""
    folded = fold(text)
    found: list[DaySpan] = []
    for pattern in _PATTERNS:
        taken: list[tuple[int, int]] = []
        for m in pattern.finditer(folded):
            word = m.groupdict().get("mon")
            if word and word.isascii() and text[m.start("mon")].islower():
                continue  # "it may 10 times" is no day
            span = _span(m)
            if span is not None:
                found.append(span)
                taken.append((span.start, span.end))
        folded = blank(folded, taken)  # a day is read once
    found.extend(_range_ends(folded, found))
    return sorted(found, key=lambda f: f.start)


def _range_ends(folded: str, days: Sequence[DaySpan]) -> list[DaySpan]:
    """The other day of "8 and 14 December" and "Dec 8-14": it borrows the
    month and the year of the written one."""
    out: list[DaySpan] = []
    for day in days:
        before = _DAY_BEFORE.search(folded, max(0, day.start - 20), day.start)
        after = _DAY_AFTER.match(folded, day.end)
        for m in (before, after):
            number = int(m["d"]) if m and day.day else 0
            if m and 1 <= number <= 31:
                out.append(DaySpan(m.start("d"), m.end("d"), day.year, day.month, number))
    return out


def read_years(text: str) -> list[DaySpan]:
    """Every year ``text`` names alone ("in 2024", "fiscal 2025", a cell
    with only a year)."""
    folded = fold(text)
    return [DaySpan(m.start("y"), m.end("y"), int(m["y"])) for m in _YEAR_ALONE.finditer(folded)]


def read_months(text: str) -> list[DaySpan]:
    """Every month ``text`` names alone ("in November", a cell with only a month)."""
    return [
        DaySpan(m.start("mon"), m.end("mon"), month=_month(m["mon"]))
        for m in _MONTH_ALONE.finditer(fold(text))
        if not text[m.start("mon")].islower() or not m["mon"].isascii()
    ]


def read_weekdays(text: str) -> list[DaySpan]:
    """Every day of the week ``text`` names ("on Friday", "Friday's close")."""
    return [
        DaySpan(m.start(), m.end(), weekday=_WEEKDAYS[m[0]]) for m in _WEEKDAY.finditer(fold(text))
    ]


def _span(m: re.Match[str]) -> DaySpan | None:
    parts = m.groupdict()
    month = int(parts["m"]) if parts.get("m") else _month(str(parts.get("mon") or ""))
    if month is None:
        return None
    year = int(parts["y"]) if parts.get("y") else None
    day = int(parts["d"]) if parts.get("d") else None
    try:
        date(year or 2024, month, day or 1)  # 2024: a leap year, so 29 February is a day
    except ValueError:
        return None
    return DaySpan(m.start(), m.end(), year, month, day)


def blank(text: str, spans: Sequence[tuple[int, int]]) -> str:
    """``text`` with ``spans`` as blanks, the same length."""
    chars = list(text)
    for start, end in spans:
        chars[start:end] = " " * (end - start)
    return "".join(chars)


__all__ = ["DaySpan", "blank", "read_days", "read_months", "read_weekdays", "read_years"]
