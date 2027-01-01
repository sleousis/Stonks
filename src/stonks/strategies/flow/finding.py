"""Blocks for an idea in plain words (REQ-FLOW-AI-1, -2).

The assistant asks with one phrase per part of an idea and gets the few
blocks that fit, short enough for a small model: what each gives and reads,
and its settings with bounds. A part no block can do comes back as missing,
so it is named and nothing simpler takes its place.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import cache
from typing import Any

from stonks.strategies.flow.base import Block
from stonks.strategies.flow.catalogue import setting_facts
from stonks.strategies.flow.missing import Missing, asked_for
from stonks.strategies.flow.registry import block_registry, plain_text

#: Blocks per phrase.
MOST = 3

_WORD = re.compile(r"[^\W_]+")
#: Words that say nothing about which block.
_EMPTY = frozenset(
    _WORD.findall(
        "a an and any as at be buy by day days for from has have if in is it its last not of on "
        "or over own per sell some stock stocks than that the them then to when which with "
        "αγορα αν απο για δεν εαν ειναι ενα ενασ η ημερεσ και καθε κατω με μετα μια μου να ο οι "
        "ολα οταν πανω που πουλα σε στα στη στην στισ στο στον τα τασ την τησ τι τισ το τον του "
        "τουσ των ωσ μετοχη μετοχεσ"
    )
)
#: What people say -> words our blocks use, where the two differ.
_ALSO: dict[str, str] = {
    "cheap": "value earnings",
    "dip": "fallen",
    "drop": "fallen",
    "drops": "fallen",
    "falls": "fallen",
    "momentum": "change",
    "return": "change",
    "returns": "change",
    "oversold": "rsi",
    "overbought": "rsi",
    "volatile": "volatility range",
    "breakout": "highest high",
    "monthly": "schedule",
    "weekly": "schedule",
    "stop": "stop loss",
    "φθηνεσ": "κερδη",
    "ορμη": "αποδοση",
}


@dataclass(frozen=True)
class Found:
    idea: str
    blocks: tuple[Block, ...]
    missing: tuple[Missing, ...]


def find_blocks(idea: str) -> Found:
    """At most :data:`MOST` blocks for ``idea``, best match first, and what
    in it no block can do."""
    missing = tuple(asked_for(idea))
    named = block_registry().get(idea.strip())
    if named is not None and named.offered:  # a kind taken from the whole list
        return Found(idea, (named,), ())
    words = [w for w in _WORD.findall(plain_text(idea)) if len(w) > 1 and w not in _EMPTY]
    words += [w for said in list(words) for w in _ALSO.get(said, "").split()]
    if not words:
        return Found(idea, (), missing)
    scored: list[tuple[float, int, Block]] = []
    for place, block in enumerate(b for b in block_registry().values() if b.offered):
        names, rest = _texts(block)
        score = sum(3.0 if _in(w, names) else 1.0 if _in(w, rest) else 0.0 for w in words)
        if score:
            # of two that hold the same words, the one with the shorter name is nearer
            scored.append((-score / len(words), place, block))
    scored.sort(key=lambda s: (s[0], len(s[2].name.en), s[1]))
    best = scored[0][0] if scored else 0.0
    near = [b for s, _, b in scored if s <= best / 2]
    return Found(idea, tuple(near[:MOST]), missing)


def _in(word: str, words: frozenset[str]) -> bool:
    """The word, or one with the same start: "averages", "μέσου"."""
    stem = word[: max(4, len(word) - 2)] if len(word) > 4 else word
    return any(w == word or (len(stem) >= 4 and w.startswith(stem)) for w in words)


@cache
def _texts(block: Block) -> tuple[frozenset[str], frozenset[str]]:
    def words(*texts: str) -> frozenset[str]:
        return frozenset(_WORD.findall(plain_text(" ".join(texts))))

    names = words(*block.name.texts(), *block.trade_name.texts(), block.kind.replace(".", " "))
    settings = [t for w in block.settings.values() for t in w.label.texts()]
    choices = [t for w in block.settings.values() for c in w.choices.values() for t in c.texts()]
    return names, words(*block.sentence.texts(), *block.question.words.texts(), *settings, *choices)


def compact(block: Block) -> dict[str, Any]:
    """A block in as few words as a model needs to add one."""
    out: dict[str, Any] = {
        "kind": block.kind,
        "name": block.name.en,
        "does": block.sentence.en,
        "gives": list(block.outputs),
    }
    reads = {
        i.name: f"{i.takes}{'' if i.required else ', optional'}: {i.label.en}" for i in block.inputs
    }
    if block.named_inputs is not None:
        reads["any name of yours, such as a or b"] = str(block.named_inputs)
    if reads:
        out["in"] = reads
    settings: dict[str, Any] = {}
    for name, fact in setting_facts(block).items():
        words = block.settings[name]
        if words.stamped:  # the server writes it
            continue
        one = {k: v for k, v in fact.items() if v is not None and v is not False}
        if "choices" in one:
            one["choices"] = [c for c in one["choices"] if block.offers(name, c)]
        settings[name] = {"is": words.label.en, **one}
        if words.unit:
            settings[name]["unit"] = words.unit
    if settings:
        out["set"] = settings
    if block.start:
        out["start"] = dict(block.start)
    return out


def every_block() -> dict[str, str]:
    """``kind -> plain name`` of every block of the Add list."""
    return {b.kind: b.name.en for b in block_registry().values() if b.offered}
