"""What changed between two versions of a strategy, in words (REQ-FLOW-VER-1,
REQ-FLOW-VER-3).

Every sentence is whole in both languages, so a client only shows it. Blocks
are told apart by id: a block that keeps its id was changed, never removed
and added again.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Literal

from stonks.strategies.flow import conditions
from stonks.strategies.flow.base import Block, Setting
from stonks.strategies.flow.document import FlowBlock, FlowDocument
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.trace import number
from stonks.strategies.flow.words import Words

ChangeKind = Literal["added", "removed", "changed", "text"]

NONE = Words("nothing", "τίποτα")
YES = Words("on", "ναι")
NO = Words("off", "όχι")

_ADDED = Words("Added “{b}”.", "Προστέθηκε «{b}».")
_REMOVED = Words("Removed “{b}”.", "Αφαιρέθηκε «{b}».")
_OFF = Words("Switched “{b}” off.", "Έκλεισε το «{b}».")
_ON = Words("Switched “{b}” on again.", "Άνοιξε ξανά το «{b}».")
_VERSION = Words(
    "“{b}” now works out version {n} of its maths.",
    "Το «{b}» υπολογίζει πλέον με την έκδοση {n}.",
)
_SETTING = Words("“{b}”: {s} went from {x} to {y}.", "«{b}»: {s} από {x} σε {y}.")
_LIMIT = Words("“{b}”: a limit went from {x} to {y}.", "«{b}»: ένα όριο από {x} σε {y}.")
_TRIES = Words(
    "“{b}”: the lab may now try {x} to {y} for “{s}”.",
    "«{b}»: το εργαστήριο μπορεί πλέον να δοκιμάσει από {x} έως {y} για «{s}».",
)
_TRIES_NOT = Words(
    "“{b}”: the lab no longer tries other values for “{s}”.",
    "«{b}»: το εργαστήριο δεν δοκιμάζει πια άλλες τιμές για «{s}».",
)
_CONDITION = Words("a condition", "μια συνθήκη")
_ROWS = Words("The conditions of “{b}” changed.", "Άλλαξαν οι συνθήκες στο «{b}».")
_NAMES = Words(
    "“{b}”: {x} stocks became {y}, {n} of them new.",
    "«{b}»: από {x} τίτλους σε {y}, από τους οποίους {n} νέοι.",
)
_READS = Words("“{b}”: {i} now reads “{x}”.", "«{b}»: {i} διαβάζει πλέον «{x}».")
_READS_NOT = Words("“{b}”: {i} no longer reads anything.", "«{b}»: {i} δεν διαβάζει πια κάτι.")
_INTERVAL = Words("Decides on candles of {y}, not {x}.", "Αποφασίζει σε κεριά {y} αντί για {x}.")
_RENAMED = Words("Renamed to “{y}”.", "Μετονομάστηκε σε «{y}».")
_NOTES = Words("The notes changed.", "Άλλαξαν οι σημειώσεις.")
_WHY = Words("The reason why it should work changed.", "Άλλαξε ο λόγος που θα έπρεπε να αποδίδει.")


@dataclass(frozen=True)
class Change:
    kind: ChangeKind
    text: Words
    #: The block it is about, or ``None`` for the strategy as a whole.
    block: str | None = None


def changes(before: FlowDocument, after: FlowDocument) -> list[Change]:
    """Every difference, blocks first in the order of ``after``. The layout
    and the order of the blocks change nothing, so they are not named."""
    old = {b.id: b for b in before.blocks}
    new = {b.id: b for b in after.blocks}
    name_old, name_new = names_of(before), names_of(after)
    out: list[Change] = []
    for i, b in new.items():
        was = old.get(i)
        if was is None or was.kind != b.kind:
            if was is not None:
                out.append(Change("removed", _REMOVED.fill(b=name_old[i]), i))
            out.append(Change("added", _ADDED.fill(b=name_new[i]), i))
        else:
            said = _block_changes(was, b, name_new)
            out += [Change("changed", words, i) for words in said]
    out += [Change("removed", _REMOVED.fill(b=name_old[i]), i) for i in old if i not in new]
    if before.decides.interval != after.decides.interval:
        words = _INTERVAL.fill(x=before.decides.interval, y=after.decides.interval)
        out.append(Change("changed", words))
    if before.name != after.name:
        out.append(Change("text", _RENAMED.fill(y=after.name)))
    if before.description != after.description:
        out.append(Change("text", _NOTES))
    if before.hypothesis != after.hypothesis:
        out.append(Change("text", _WHY))
    return out


def names_of(document: FlowDocument) -> dict[str, Words]:
    """What each block is called here. Two blocks of one name say their
    length or, without one, their id."""
    plain = {b.id: _plain_name(b) for b in document.blocks}
    count: dict[str, int] = {}
    for words in plain.values():
        count[words.en] = count.get(words.en, 0) + 1
    out: dict[str, Words] = {}
    for b in document.blocks:
        words = plain[b.id]
        if count[words.en] > 1:
            length = b.set.get("period")
            mark = str(length) if _is_number(length) else b.id
            words = Words(f"{words.en} ({mark})", f"{words.el} ({mark})")
        out[b.id] = words
    return out


def _plain_name(b: FlowBlock) -> Words:
    block = get_block(b.kind, b.v) or get_block(b.kind)
    return block.name if block is not None else Words(b.id, b.id)


def _block_changes(was: FlowBlock, now: FlowBlock, names: Mapping[str, Words]) -> list[Words]:
    block = get_block(now.kind, now.v) or get_block(now.kind)
    name = names[now.id]
    out: list[Words] = []
    if was.v != now.v:
        out.append(_VERSION.fill(b=name, n=now.v))
    if was.off != now.off:
        out.append((_OFF if now.off else _ON).fill(b=name))
    if block is None:
        return out
    if any(k in conditions.FORMS for k in (*was.set, *now.set)) and was.set != now.set:
        out.append(_conditions(was.set, now.set).fill_name(name))
    else:
        out += _settings(block, was.set, now.set, name)
    out += _ranges(block, was, now, name)
    for key in dict.fromkeys((*was.inputs, *now.inputs)):
        source = now.inputs.get(key)
        if was.inputs.get(key) == source:
            continue
        into = block.input(key)
        # an input a person named is part of the conditions, said above
        if into is None or key not in {i.name for i in block.inputs}:
            continue
        label = Words(f"“{into.label.en}”", f"«{into.label.el}»")
        if source is None:
            out.append(_READS_NOT.fill(b=name, i=label))
        else:
            out.append(_READS.fill(b=name, i=label, x=names.get(source, Words(source, source))))
    return out


@dataclass(frozen=True)
class _About:
    """A sentence that still needs the name of its block."""

    words: Words
    values: Mapping[str, Words]

    def fill_name(self, name: Words) -> Words:
        return self.words.fill(b=name, **self.values)


def _conditions(was: Mapping[str, Any], now: Mapping[str, Any]) -> _About:
    """One limit that moved is said with its numbers, anything else as a
    whole."""
    a: list[float] = []
    b: list[float] = []
    if _without_numbers(was, a) == _without_numbers(now, b) and len(a) == len(b):
        moved = [(x, y) for x, y in zip(a, b, strict=True) if x != y]
        if len(moved) == 1:
            x, y = moved[0]
            return _About(_LIMIT, {"x": number(x), "y": number(y)})
    return _About(_ROWS, {})


def _without_numbers(value: Any, found: list[float]) -> Any:
    if _is_number(value):
        found.append(float(value))
        return 0
    if isinstance(value, Mapping):
        return {k: _without_numbers(v, found) for k, v in sorted(value.items())}
    if isinstance(value, list):
        return [_without_numbers(v, found) for v in value]
    return value


def _settings(
    block: Block, was: Mapping[str, Any], now: Mapping[str, Any], name: Words
) -> list[Words]:
    out: list[Words] = []
    for key, setting in block.settings.items():
        if setting.stamped:
            continue
        default = _default(block, key)
        x, y = was.get(key, default), now.get(key, default)
        if x == y:
            continue
        if isinstance(x, list) and isinstance(y, list) and not setting.choices:
            fresh = len([v for v in y if v not in x])
            out.append(_NAMES.fill(b=name, x=len(x), y=len(y), n=fresh))
            continue
        label = Words(f"“{setting.label.en}”", f"«{setting.label.el}»")
        out.append(_SETTING.fill(b=name, s=label, x=_value(x, setting), y=_value(y, setting)))
    return out


def _ranges(block: Block, was: FlowBlock, now: FlowBlock, name: Words) -> list[Words]:
    """The values the lab may try, which change how often it is tested."""
    out: list[Words] = []
    for key in dict.fromkeys((*was.tries, *now.tries)):
        span = now.tries.get(key)
        if was.tries.get(key) == span:
            continue
        setting = block.settings.get(key)
        label = setting.label if setting is not None else _CONDITION
        if span is None:
            out.append(_TRIES_NOT.fill(b=name, s=label))
            continue
        low, high = (number(v) if setting is None else _value(v, setting) for v in span)
        out.append(_TRIES.fill(b=name, s=label, x=low, y=high))
    return out


def _default(block: Block, key: str) -> Any:
    fields = block.Settings.model_fields
    field = fields.get(key) or next((f for f in fields.values() if f.alias == key), None)
    if field is None or field.is_required():
        return None
    return field.get_default(call_default_factory=True)


def value_of(block: Block, key: str, found: Mapping[str, Any]) -> Words:
    """What the setting ``key`` of ``block`` holds, in words."""
    return _value(found.get(key, _default(block, key)), block.settings[key])


def _value(value: Any, setting: Setting) -> Words:
    if value is None:
        return NONE
    if isinstance(value, bool):
        return YES if value else NO
    if isinstance(value, str):
        return setting.choices.get(value, Words(value, value))
    if isinstance(value, list):
        parts = [_value(v, setting) for v in value]
        return Words(", ".join(p.en for p in parts), ", ".join(p.el for p in parts)) or NONE
    if setting.unit == "share":
        shown = number(round(value * 100, 6))
        return Words(f"{shown.en}%", f"{shown.el}%")
    return number(value)


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)
