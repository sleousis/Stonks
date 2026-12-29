"""The numeric grounding check (roadmap 23.8).

Small models invent numbers. Every number in a reply must appear in a
tool result of that turn (or in the person's own message). Matching is
tolerant:

- rounding: a number written with ``d`` decimals matches any value within
  half a unit of its last digit (``1.4`` matches ``1.4237``);
- percent: ``1.6%`` matches ``0.0164`` (a fraction) and ``1.6`` (a percent
  field);
- units: ``1.2M``, ``10.5k``, ``3bn``, ``2 million``, ``3,85 τρισ.`` are
  scaled first, and ``28.4x``, ``25 bps`` and ``5 percent`` are read whole;
- sign: ``a loss of 2.1%`` matches ``-0.021``;
- text: numbers inside strings of a tool result count, and so does the
  length of every list (``5 positions``).

Dates, times, list markers and numbers glued to letters (``P21``, ``Q3``)
are not checked. Small integers (``free_integers_upto``) and years are
free by default. The loop (:mod:`stonks.assistant.loop`) flags a reply that
fails, or asks the model once to rewrite it citing its tools.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

GroundingMode = Literal["off", "flag", "rewrite"]


class GroundingSettings(BaseModel):
    """``[assistant.grounding]``: the numeric grounding check."""

    model_config = ConfigDict(extra="forbid")

    #: off: no check. flag: add a note naming the numbers no tool returned.
    #: rewrite: ask the model once to cite or drop them, then flag if needed.
    mode: GroundingMode = "flag"
    #: Whole numbers up to this are not checked ("2 ideas").
    free_integers_upto: int = Field(default=3, ge=0, le=1000)
    #: Four-digit years 1900 to 2100 are not checked.
    ignore_years: bool = True


_SCALES: dict[str, float] = {
    "k": 1e3,
    "thousand": 1e3,
    "m": 1e6,
    "mn": 1e6,
    "million": 1e6,
    "b": 1e9,
    "bn": 1e9,
    "billion": 1e9,
    "t": 1e12,
    "tn": 1e12,
    "trn": 1e12,
    "trillion": 1e12,
}
#: Greek scale words by how they start: "εκατ.", "εκατομμύρια", "δισ.", "τρισ.".
_GREEK_SCALES: tuple[tuple[str, float], ...] = (
    ("χιλ", 1e3),
    ("εκατ", 1e6),
    ("δισ", 1e9),
    ("τρισ", 1e12),
)
_PERCENT_WORDS = r"%|percentage\spoints?\b|pp\b|ποσοστιαί(?:ες|α)\sμονάδ(?:ες|α)|per\s?cent\b|pct\b|τοις εκατ[οό]ν?"
_GREEK_UNITS = (
    r"χιλ(?:ιάδες|ιάδων|\.)|εκατ(?:ομμύρι[οα]|ομμυρίων|\.)"
    r"|δισ(?:εκατομμύρι[οα]|εκατομμυρίων|\.)|τρισ(?:εκατομμύρι[οα]|εκατομμυρίων|\.)"
)

_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?Z?)?")
_TIME = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_MARKER = re.compile(r"(?m)^\s*\d+[.)](?=\s)")
_NUMBER = re.compile(
    r"(?<![\w.,])(?P<sign>[-+−])?(?P<cur>[$€£])?"
    r"(?P<num>"
    # 1.234,56 (German, Greek): dot groups then a decimal comma
    r"\d{1,3}(?:\.\d{3})+,\d+"
    # 1.234.567: two or more dot groups are thousands
    r"|\d{1,3}(?:\.\d{3}){2,}(?![.,]\d)"
    # 1,234.56 (English): comma groups, an optional decimal point
    r"|\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![.,]\d)"
    # 3 456,7 (French): narrow or no-break space groups
    r"|\d{1,3}(?:[\u00a0\u202f]\d{3})+(?:,\d+)?"
    # 12,5: a decimal comma with one or two digits
    r"|\d+,\d{1,2}(?![.,]?\d)"
    r"|\d+(?:\.\d+)?"
    r")"
    rf"(?:[\s\u00a0]?(?P<unit>{_PERCENT_WORDS}|thousand|million|billion|trillion|bps|points?"
    rf"|mn|bn|tn|trn|[kKmMbBT]|[x×](?!\s*\d)|{_GREEK_UNITS})(?![\w]))?"
    # never the front part of a longer number
    r"(?![\w]|[.,]\d)"
)
_EN_GROUPS = re.compile(r"\d{1,3}(?:,\d{3})+")
_ONE_DOT_GROUP = re.compile(r"\d{1,3}\.\d{3}")


@dataclass(frozen=True)
class NumberMention:
    """A number as written in the text."""

    text: str
    #: The written value, without sign or unit.
    value: float
    decimals: int
    scale: float = 1.0
    percent: bool = False
    negative: bool = False
    currency: bool = False
    #: A multiple: ``28.4x``.
    multiple: bool = False
    #: Basis points: ``25 bps``.
    bps: bool = False
    #: ``2.48 points``: of an index, or of a percent.
    points: bool = False
    #: The other reading of an ambiguous form (``1.234`` is 1234 in German).
    alternative: float | None = None
    #: Where the mention starts in the text.
    start: int = 0

    @property
    def is_integer(self) -> bool:
        return (
            self.decimals == 0
            and self.scale == 1.0
            and not (self.percent or self.multiple or self.bps or self.points)
        )

    def targets(self) -> list[tuple[float, float]]:
        """``(value, tolerance)`` pairs this mention may stand for."""
        half = 0.5 * 10.0**-self.decimals
        out = [(self.value * self.scale, half * self.scale)]
        if self.alternative is not None:
            out.append((self.alternative * self.scale, 0.5 * self.scale))
        if self.percent or self.bps or self.points:
            out.append((self.value / 100.0, half / 100.0))
        if self.bps:
            out.append((self.value / 10_000.0, half / 10_000.0))
        return out


@dataclass(frozen=True)
class GroundingReport:
    ok: bool
    #: Numbers checked (free ones left out).
    checked: int
    #: The mentions no tool result supports, as written.
    ungrounded: list[str] = field(default_factory=list[str])

    def as_dict(self) -> dict[str, Any]:
        return {"ok": self.ok, "checked": self.checked, "ungrounded": list(self.ungrounded)}


def _blank(match: re.Match[str]) -> str:
    return " " * len(match.group(0))


def extract_numbers(text: str) -> list[NumberMention]:
    """The numbers of ``text`` a reader would take as figures."""
    cleaned = _MARKER.sub(_blank, _TIME.sub(_blank, _DATE.sub(_blank, text or "")))
    out: list[NumberMention] = []
    for m in _NUMBER.finditer(cleaned):
        value, decimals, alternative = parse_number(m.group("num"))
        if not math.isfinite(value):
            continue  # hundreds of digits in a row are no figure
        unit = (m.group("unit") or "").lower()
        percent = re.fullmatch(_PERCENT_WORDS, unit) is not None
        out.append(
            NumberMention(
                text=m.group(0).strip(),
                value=value,
                decimals=decimals,
                scale=_scale(unit),
                percent=percent,
                negative=m.group("sign") in ("-", "−"),
                currency=m.group("cur") is not None,
                multiple=unit in ("x", "×"),
                bps=unit == "bps",
                points=unit in ("point", "points"),
                alternative=alternative,
                start=m.start(),
            )
        )
    return out


def _scale(unit: str) -> float:
    for start, scale in _GREEK_SCALES:
        if unit.startswith(start):
            return scale
    return _SCALES.get(unit, 1.0)


def parse_number(text: str) -> tuple[float, int, float | None]:
    """``(value, decimals, other reading)`` of a written number in English
    or European form (CHAT-GRND-12): ``1,234.5``, ``1.234,5``, ``3 456,7``,
    ``12,5``. ``1.234`` is ambiguous: 1.234, or 1234 as the other reading."""
    raw = text.replace("\u00a0", "").replace("\u202f", "")
    if "," in raw and "." in raw:
        point = max(raw.rfind(","), raw.rfind("."))
        whole = raw[:point].replace(",", "").replace(".", "")
        dec = raw[point + 1 :]
    elif "," in raw:
        if _EN_GROUPS.fullmatch(raw):
            whole, dec = raw.replace(",", ""), ""
        else:
            whole, _, dec = raw.partition(",")
    elif raw.count(".") > 1:
        whole, dec = raw.replace(".", ""), ""
    else:
        whole, _, dec = raw.partition(".")
    value = float(f"{whole}.{dec}" if dec else whole)
    alternative = float(raw.replace(".", "")) if _ONE_DOT_GROUP.fullmatch(raw) else None
    return value, len(dec), alternative


def grounded_values(payloads: Iterable[Any]) -> set[float]:
    """Every number a set of tool results holds (absolute values)."""
    found: set[float] = set()
    stack: list[Any] = list(payloads)
    while stack:
        item = stack.pop()
        if isinstance(item, bool) or item is None:
            continue
        if isinstance(item, int | float):
            found.add(abs(float(item)))
        elif isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list | tuple):
            found.add(float(len(item)))
            stack.extend(item)
        elif isinstance(item, str):
            parsed = _json(item)
            if parsed is not None:
                stack.append(parsed)
                continue
            for mention in extract_numbers(item):
                for value, _ in mention.targets():
                    found.add(abs(value))
    return found


def check_grounding(
    reply: str,
    payloads: Sequence[Any],
    *,
    user_texts: Sequence[str] = (),
    settings: GroundingSettings | None = None,
) -> GroundingReport:
    """Whether every figure in ``reply`` appears in ``payloads`` (the tool
    results of the turn) or the person's own words."""
    cfg = settings or GroundingSettings()
    values = sorted(grounded_values([*payloads, *user_texts]))
    ungrounded: list[str] = []
    checked = 0
    for mention in extract_numbers(reply):
        if _free(mention, cfg):
            continue
        checked += 1
        if not any(_near(values, target, tol) for target, tol in mention.targets()):
            ungrounded.append(mention.text)
    return GroundingReport(ok=not ungrounded, checked=checked, ungrounded=ungrounded)


def flag_note(report: GroundingReport) -> str:
    """The line added under a reply whose numbers were not all found."""
    shown = ", ".join(report.ungrounded[:8])
    return f"\n\nCheck these numbers: no tool result in this answer shows {shown}."


def rewrite_request(report: GroundingReport) -> str:
    """What the loop asks the model when it rewrites a reply."""
    shown = ", ".join(report.ungrounded[:12])
    return (
        f"Your reply states numbers that no tool result in this turn contains: {shown}. "
        "Rewrite the reply. Keep only numbers you can copy from a tool result, name the tool "
        "each one came from, and drop or call a tool for the rest. Do not call a tool now."
    )


# ---- helpers ---------------------------------------------------------------------


def _free(mention: NumberMention, cfg: GroundingSettings) -> bool:
    if not mention.is_integer or mention.currency:
        return False
    if mention.value <= cfg.free_integers_upto:
        return True
    return cfg.ignore_years and 1900 <= mention.value <= 2100 and len(mention.text) == 4


def _near(values: Sequence[float], target: float, tol: float) -> bool:
    slack = tol + 1e-9 * max(1.0, abs(target))
    lo, hi = abs(target) - slack, abs(target) + slack
    # values is sorted: binary search for the first value >= lo
    left, right = 0, len(values)
    while left < right:
        mid = (left + right) // 2
        if values[mid] < lo:
            left = mid + 1
        else:
            right = mid
    return left < len(values) and values[left] <= hi


def _json(text: str) -> Any:
    stripped = text.strip()
    if not stripped or stripped[0] not in "{[":
        return None
    try:
        return json.loads(stripped)
    except ValueError:
        return None
