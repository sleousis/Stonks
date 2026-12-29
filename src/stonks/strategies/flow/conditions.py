"""Nested conditions as short JSON rows.

A row is ``["rsi", "<", 30]``: an input of the block or a number on each
side. Rows nest in ``{"all": [...]}``, ``{"any": [...]}`` and ``{"not": ...}``.
A block holding exactly one bare row writes ``{"is": [...]}``.

The bounds are those of a version 1 rule spec (REQ-STRAT-STUDIO-3), and every
walk here uses a stack, so a hostile nesting cannot exhaust Python's.
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any, TypeGuard, get_args

from stonks.strategies.flow.document import ID_PATTERN
from stonks.strategies.rules.spec import MAX_DEPTH, MAX_NODES, ComparisonOp

OPS: tuple[str, ...] = get_args(ComparisonOp)
GROUPS = ("all", "any")
FORMS = (*GROUPS, "not", "is")
#: Rows in one group, as in a version 1 spec.
MAX_ROWS = 32

_ID = re.compile(ID_PATTERN)


def form_of(settings: Mapping[str, Any]) -> tuple[str, Any] | None:
    """The one filled form of a block's settings, or ``None`` when there is
    none or more than one."""
    filled = [(k, settings[k]) for k in FORMS if settings.get(k) is not None]
    return filled[0] if len(filled) == 1 else None


def _children(form: str, value: Any) -> list[Any] | None:
    """The rows under a group or a not, or ``None`` for a wrong shape."""
    if form in GROUPS:
        return value if isinstance(value, list) else None
    return [value]


def _split(row: Any) -> tuple[str, Any] | None:
    """``(form, value)`` of a nested row: a triple is an ``is``."""
    if isinstance(row, list):
        return ("is", row)
    if isinstance(row, dict) and len(row) == 1:
        form, value = next(iter(row.items()))
        if form in (*GROUPS, "not"):
            return (form, value)
    return None


def walk(settings: Mapping[str, Any]) -> Iterator[tuple[str, str, Any, int]]:
    """Every part as ``(path, form, value, depth)``. A part with a wrong
    shape comes back with the form ``"?"``. Stops past the size bounds."""
    top = form_of(settings)
    if top is None:
        return
    stack: list[tuple[str, str, Any, int]] = [(top[0], top[0], top[1], 1)]
    seen = 0
    while stack:
        path, form, value, depth = stack.pop()
        seen += 1
        rows = _children(form, value) if form in (*GROUPS, "not") else []
        yield (path, "?" if rows is None else form, value, depth)
        if rows is None or seen > MAX_NODES or depth > MAX_DEPTH:
            continue
        for i, row in reversed(list(enumerate(rows[: MAX_NODES + 1]))):
            at = f"{path}[{i}]" if form in GROUPS else path
            part = _split(row)
            stack.append((at, "?", row, depth + 1) if part is None else (at, *part, depth + 1))


def is_id(value: Any) -> bool:
    return isinstance(value, str) and _ID.fullmatch(value) is not None


def is_number(value: Any) -> TypeGuard[float]:
    if not isinstance(value, int | float) or isinstance(value, bool):
        return False
    try:
        return math.isfinite(float(value))
    except OverflowError:  # an integer past what a float holds
        return False


def is_row(value: Any) -> bool:
    """``[side, op, side]`` with a known comparison."""
    return (
        isinstance(value, list)
        and len(value) == 3
        and isinstance(value[1], str)
        and value[1] in OPS
        and all(is_number(s) or is_id(s) for s in (value[0], value[2]))
    )


def deciding_rows(
    settings: Mapping[str, Any], holds: Callable[[str], bool | None]
) -> tuple[bool | None, list[str]]:
    """The answer of the rows, and the paths (as :func:`walk` spells them) of
    the rows that gave it. ``holds`` says whether the row at a path is true.

    A row that did not matter is left out: when "all" says no, its rows that
    said yes, and when "any" says yes, its rows that said no. Under "not" the
    row that decides is the one that decides its inside. Only for settings
    that passed the checks, so the depth is bounded."""

    def build(path: str, form: str, value: Any) -> tuple[bool | None, list[str]]:
        if form == "is":
            return holds(path), [path]
        if form == "not":
            said, rows = build(path, *part_of(value))
            return (None if said is None else not said), rows
        parts = [build(f"{path}[{i}]", *part_of(row)) for i, row in enumerate(value)]
        decides = form == "any"
        if any(said is decides for said, _ in parts):
            answer: bool | None = decides
        else:
            answer = None if any(said is None for said, _ in parts) else not decides
        return answer, [p for said, rows in parts if said is answer for p in rows]

    top = form_of(settings)
    return (None, []) if top is None else build(top[0], *top)


def needed_rows(settings: Mapping[str, Any]) -> list[Any]:
    """The rows that must each be true for the answer to be yes: every row of
    an "all", and none under "any" with a choice or under "not"."""
    needed: list[Any] = []
    top = form_of(settings)
    stack = [] if top is None else [top]
    while stack:
        form, value = stack.pop()
        if form == "is":
            needed.append(value)
        elif form == "all" or (form == "any" and len(value) == 1):
            stack += [part_of(row) for row in reversed(value)]
    return needed


def names_read(settings: Mapping[str, Any]) -> list[str]:
    """The inputs the rows read, in order, each once."""
    found: dict[str, None] = {}
    for _, form, value, _ in walk(settings):
        if form == "is" and is_row(value):
            found.update({s: None for s in (value[0], value[2]) if isinstance(s, str)})
    return list(found)


def to_rule(settings: Mapping[str, Any], ids: Mapping[str, str]) -> dict[str, Any]:
    """A version 1 condition tree. ``ids`` maps an input to its indicator.
    Only for settings that passed the checks, so the depth is bounded."""

    def side(value: Any) -> dict[str, Any]:
        if isinstance(value, str):
            return {"type": "indicator", "id": ids[value]}
        return {"type": "constant", "value": float(value)}

    def build(form: str, value: Any) -> dict[str, Any]:
        if form == "is":
            left, op, right = value
            return {"type": "compare", "left": side(left), "op": op, "right": side(right)}
        if form == "not":
            return {"type": "not", "condition": build(*part_of(value))}
        return {"type": form, "conditions": [build(*part_of(row)) for row in value]}

    top = form_of(settings)
    assert top is not None
    return build(*top)


def part_of(row: Any) -> tuple[str, Any]:
    """``(form, value)`` of a row that passed the checks."""
    part = _split(row)
    assert part is not None
    return part


def from_rule(condition: Any, *, most_depth: int = MAX_DEPTH) -> dict[str, Any] | None:
    """The settings that read as a version 1 condition tree, or ``None`` when
    the tree is not one (an unfinished draft can hold anything)."""

    def side(raw: Any) -> Any:
        if not isinstance(raw, dict):
            return None
        if raw.get("type") == "indicator":
            found = raw.get("id")
            return found if is_id(found) else None
        value = raw.get("value")
        return value if raw.get("type") == "constant" and is_number(value) else None

    def build(raw: Any, depth: int) -> dict[str, Any] | list[Any] | None:
        if not isinstance(raw, dict) or depth > most_depth:
            return None
        kind = raw.get("type")
        if kind == "compare":
            row = [side(raw.get("left")), raw.get("op"), side(raw.get("right"))]
            return row if is_row(row) else None
        if kind == "not":
            inner = build(raw.get("condition"), depth + 1)
            return None if inner is None else {"not": inner}
        rows = raw.get("conditions")
        if kind not in GROUPS or not isinstance(rows, list) or len(rows) > MAX_ROWS:
            return None
        built = [build(r, depth + 1) for r in rows]
        return None if any(b is None for b in built) else {str(kind): built}

    found = build(condition, 1)
    if found is None:
        return None
    settings = {"is": found} if isinstance(found, list) else found
    return settings if sum(1 for _ in walk(settings)) <= MAX_NODES else None


def meaning(settings: Mapping[str, Any], inputs: Mapping[str, str]) -> Any:
    """The rows with each input replaced by what feeds it. The order inside
    "all" and "any" does not change the answer, so it does not count."""

    def key(value: Any) -> str:
        return json.dumps(value, sort_keys=True)

    def build(form: str, value: Any) -> Any:
        if form == "is":
            if not is_row(value):
                return value
            return [
                {"input": inputs.get(s, "")} if isinstance(s, str) else float(s)
                for s in (value[0], value[2])
            ] + [value[1]]
        if form == "not":
            part = _split(value)
            return {"not": value if part is None else build(*part)}
        rows = [row if (p := _split(row)) is None else build(*p) for row in value]
        # One row is the same question with or without its group.
        return rows[0] if len(rows) == 1 else {form: sorted(rows, key=key)}

    top = form_of(settings)
    if top is None or any(
        f == "?" or d > MAX_DEPTH or i > MAX_NODES
        for i, (_, f, _, d) in enumerate(walk(settings), start=1)
    ):
        return dict(settings)
    return build(*top)
