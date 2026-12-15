"""The template type and the small builders the template modules share."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RuleTemplate:
    id: str
    title: str
    description: str
    spec: dict[str, Any]
    #: Where the Studio lists it: lower comes first, then by id.
    order: int = 100


def ind(id_: str) -> dict[str, str]:
    return {"type": "indicator", "id": id_}


def const(value: float) -> dict[str, Any]:
    return {"type": "constant", "value": value}


def cmp(left: dict, op: str, right: dict) -> dict[str, Any]:
    return {"type": "compare", "left": left, "op": op, "right": right}
