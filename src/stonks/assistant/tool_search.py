"""Word search over the assistant's tools, best match first (CHAT-TOOL-34).

A person asks about "fees" or "my next dividend", and a small model passes
those words on. One matching word is enough: a word in the tool's name
counts most, then its label, then its description. A word few tools have
counts more than one most tools have. Plain words only, so the same query
always gives the same list.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable
from dataclasses import dataclass

_WORD = re.compile(r"[^\W_]+")
#: Words that say nothing about which tool is meant.
_SMALL = frozenset(
    _WORD.findall(
        "a about all an and any are at be by can could do does find for from get give has have how"
        " i in is it latest let list look me my next now of on or our please see show some tell"
        " that the their them there these this to tool tools up use want was we what when where"
        " which who why will with would you your"
    )
)
_NAME, _LABEL, _ABOUT = 4.0, 3.0, 1.0
#: A query word that only starts a tool's word ("earn" for "earnings").
_START = 0.6
#: Shorter words do not count as a start: "fee" is not "feed".
_START_CHARS = 4
#: Words whose last s is no plural.
_NO_PLURAL = frozenset({"news", "series", "gas"})


@dataclass(frozen=True)
class ToolText:
    """The words one tool can be found by."""

    name: str
    label: str
    about: str = ""


def _stem(word: str) -> str:
    """The word without its plural ending: "fees" is "fee"."""
    if word in _NO_PLURAL:
        return word
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _words(text: str) -> list[str]:
    return [_stem(w) for w in _WORD.findall(text.lower())]


def _fit(word: str, words: frozenset[str]) -> float:
    if word in words:
        return 1.0
    if len(word) >= _START_CHARS and any(w.startswith(word) for w in words):
        return _START
    return 0.0


def rank(query: str, tools: Iterable[ToolText]) -> list[str]:
    """The names of the tools any word of ``query`` matches, best first. Each
    further word a tool matches lifts it, and a tie goes to the name with the
    fewest other words: "my orders" is ``list_orders``, not ``cancel_order``."""
    asked = dict.fromkeys(_stem(w) for w in _WORD.findall(query.lower()) if w not in _SMALL)
    fields = {
        t.name: (
            (_NAME, frozenset(_words(t.name))),
            (_LABEL, frozenset(_words(t.label))),
            (_ABOUT, frozenset(_words(t.about))),
        )
        for t in tools
    }
    scores: dict[str, float] = {}
    matched: dict[str, int] = {}
    for word in asked:
        hits = {
            name: best
            for name, parts in fields.items()
            if (best := max(weight * _fit(word, words) for weight, words in parts)) > 0
        }
        rarity = math.log(1 + len(fields) / len(hits)) if hits else 0.0
        for name, best in hits.items():
            scores[name] = scores.get(name, 0.0) + best * rarity
            matched[name] = matched.get(name, 0) + 1

    def order(name: str) -> tuple[float, int, str]:
        others = fields[name][0][1] - _SMALL - asked.keys()
        return -scores[name] * matched[name], len(others), name

    return sorted(scores, key=order)
