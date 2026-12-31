"""What changed between two registered strategies, in whole sentences
(REQ-LEAD-LIB-7).

Rules are compared block by block, as two versions of a draft are
(:mod:`stonks.strategies.flow.changes`). Any other strategy is compared by its
settings, through its wrappers. A person's own Python stays private, so a
change in it is said without its settings.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any

from stonks.core.params import ParameterSpec
from stonks.registry.provenance import USER_CODE_NAMESPACE
from stonks.strategies.flow.changes import NO, NONE, YES, Change, changes
from stonks.strategies.flow.rules_v1 import open_rules
from stonks.strategies.flow.trace import number
from stonks.strategies.flow.words import Words
from stonks.strategies.rule_based import RULE_STRATEGY_CLASS_PATH
from stonks.strategies.words import plain_title

__all__ = ["what_changed"]

_KIND = Words("It is now “{y}”. It was “{x}”.", "Τώρα είναι «{y}». Ήταν «{x}».")
_CODE = Words(
    "Its author changed the code or its settings. The code is private.",
    "Ο δημιουργός της άλλαξε τον κώδικα ή τις ρυθμίσεις του. Ο κώδικας είναι ιδιωτικός.",
)
_SETTING = Words("“{s}” went from {x} to {y}.", "«{s}»: από {x} σε {y}.")
_PART = Words("“{s}” changed.", "Άλλαξε το «{s}».")
_COUNT = Words("{n} names", "{n} τίτλους")

_INNER = ("inner_class_path", "inner_params")
#: A longer list of names is counted.
_MAX_NAMES = 3


def what_changed(
    old_path: str, old: Mapping[str, Any], new_path: str, new: Mapping[str, Any]
) -> list[Change]:
    """Every difference between two strategies, given as the registry keeps
    them: a class path and its settings. Empty when they are the same."""
    if any(p.startswith(USER_CODE_NAMESPACE) for p in (old_path, new_path)):
        return [] if (old_path, dict(old)) == (new_path, dict(new)) else [Change("changed", _CODE)]
    if old_path != new_path:
        return [Change("changed", _KIND.fill(x=_title(old_path), y=_title(new_path)))]
    if new_path == RULE_STRATEGY_CLASS_PATH:
        return changes(open_rules(old.get("spec")).document, open_rules(new.get("spec")).document)
    out = _settings(new_path, old, new)
    if new.get("inner_class_path") or old.get("inner_class_path"):
        out += what_changed(
            str(old.get("inner_class_path") or ""),
            old.get("inner_params") or {},
            str(new.get("inner_class_path") or ""),
            new.get("inner_params") or {},
        )
    return out


def _settings(class_path: str, old: Mapping[str, Any], new: Mapping[str, Any]) -> list[Change]:
    specs = _specs(class_path)
    out: list[Change] = []
    for name in dict.fromkeys([*specs, *new, *old]):
        if name in _INNER:
            continue
        spec = specs.get(name)
        default = spec.default if spec is not None else None
        before, after = old.get(name, default), new.get(name, default)
        if before == after:
            continue
        label = name.replace("_", " ")
        x, y = _value(before, spec), _value(after, spec)
        if x is None or y is None or x == y:
            out.append(Change("changed", _PART.fill(s=label)))
        else:
            out.append(Change("changed", _SETTING.fill(s=label, x=x, y=y)))
    return out


def _value(value: Any, spec: ParameterSpec | None) -> Words | None:
    """``value`` as people read it, or ``None`` when no short words fit."""
    if value is None:
        return NONE
    if isinstance(value, bool):
        return YES if value else NO
    if isinstance(value, int | float):
        if spec is not None and spec.unit == "fraction":
            part = number(value * 100)
            return Words(f"{part.en}%", f"{part.el}%")
        return number(value)
    if isinstance(value, str):
        return Words(f"“{value[:80]}”", f"«{value[:80]}»") if value else NONE
    if isinstance(value, list | tuple) and all(isinstance(v, str) for v in value):
        if not value:
            return NONE
        if len(value) > _MAX_NAMES:
            return _COUNT.fill(n=len(value))
        text = ", ".join(value)
        return Words(text, text)
    return None


def _class(class_path: str) -> type | None:
    module, _, name = class_path.partition(":")
    try:
        found = getattr(importlib.import_module(module), name)
    except Exception:  # a strategy that is no longer shipped
        return None
    return found if isinstance(found, type) else None


def _title(class_path: str) -> str:
    cls = _class(class_path)
    return plain_title(cls) if cls is not None else class_path.rpartition(":")[2] or "?"


def _specs(class_path: str) -> dict[str, ParameterSpec]:
    read = getattr(_class(class_path), "parameter_spec", None)
    if not callable(read):
        return {}
    try:
        return {s.name: s for s in read()}  # type: ignore[attr-defined]
    except Exception:  # the plain values still say what changed
        return {}
