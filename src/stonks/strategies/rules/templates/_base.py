"""The template type and the small builders the template modules share."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Said:
    """One text in English and Greek."""

    en: str
    el: str


@dataclass(frozen=True)
class RuleTemplate:
    id: str
    name: Said
    idea: Said
    fails: Said
    other_side: Said
    spec: dict[str, Any]
    #: Where the Studio lists it, lower first, then by id. A fixed reading
    #: order, never a past return (P1).
    order: int = 100

    @property
    def title(self) -> str:
        return self.name.en

    @property
    def description(self) -> str:
        return self.idea.en


def ind(id_: str) -> dict[str, str]:
    return {"type": "indicator", "id": id_}


def const(value: float) -> dict[str, Any]:
    return {"type": "constant", "value": value}


def cmp(left: dict, op: str, right: dict) -> dict[str, Any]:
    return {"type": "compare", "left": left, "op": op, "right": right}
