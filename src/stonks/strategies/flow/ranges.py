"""Values the lab may try, marked on the block that has them (REQ-STRAT-STUDIO-20).

A block keeps its ranges beside its settings: ``"try": {"period": [10, 20]}``,
or ``{"all[0]": [25, 35]}`` for the number in a condition, by the path
:func:`stonks.strategies.flow.conditions.walk` spells. The value in the block
stays the default. The ranges compile to the ``tunables`` of a version 1 rule
spec, so a lab run tunes a drawn strategy exactly like a written one.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator, Mapping
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from stonks.strategies.flow import conditions
from stonks.strategies.flow.base import Block, Node
from stonks.strategies.flow.document import FlowBlock
from stonks.strategies.flow.problems import Problems
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import MAX_TUNABLES

#: Ranges one strategy may have (owner decision STRAT6).
MAX_RANGES = MAX_TUNABLES
#: Where the two rules of Hold sit in a version 1 spec.
_RULES = (("buy", "entry"), ("sell", "exit"))

Places = Mapping[str, tuple[str, str]]


def number_side(row: Any) -> int | None:
    """The place of the one number in a condition row, or ``None`` when it
    compares two measures (or two numbers)."""
    if not conditions.is_row(row):
        return None
    sides = [i for i in (0, 2) if conditions.is_number(row[i])]
    return sides[0] if len(sides) == 1 else None


def rows_of(settings: Mapping[str, Any]) -> dict[str, list[Any]]:
    """Every condition row by its path."""
    return {p: v for p, form, v, _ in conditions.walk(settings) if form == "is"}


def value_of(block: Block, settings: Mapping[str, Any], name: str) -> Any:
    """The number the range ``name`` is about, or ``None`` when the block has
    none there: no such row, or a setting that is off."""
    if name in _plain_ones(block):
        default = block.Settings.model_fields[name].get_default(call_default_factory=True)
        value = settings.get(name, default)
    else:
        row = rows_of(settings).get(name) if _has_rows(block) else None
        side = number_side(row)
        value = None if side is None or row is None else row[side]
    return value if conditions.is_number(value) else None


def _plain_ones(block: Block) -> list[str]:
    """The settings that hold one number the lab may try."""
    return [n for n, s in block.settings.items() if s.can_try and n not in conditions.FORMS]


def _has_rows(block: Block) -> bool:
    return any(block.settings[n].can_try for n in conditions.FORMS if n in block.settings)


# ---- while the settings change -------------------------------------------------


def moved(
    ranges: Mapping[str, Any], block: Block, before: Mapping[str, Any], after: Mapping[str, Any]
) -> dict[str, Any]:
    """The ranges after the settings changed. One about a condition stays with
    its condition when rows are added, removed or put in a group. One whose
    setting was switched off or whose condition is gone goes away."""
    old, new = rows_of(before), rows_of(after)
    kept: dict[str, Any] = {}
    for name, span in ranges.items():
        if name not in old:
            if value_of(block, after, name) is not None or value_of(block, before, name) is None:
                kept[name] = span
            continue
        row = old[name]
        if new.get(name) == row:
            place: str | None = name
        else:
            place = next((p for p, r in new.items() if r == row and old.get(p) != row), None)
            if place is None and len(new) == len(old) and _asks_the_same(row, new.get(name)):
                place = name
        if place is not None and place not in kept:
            kept[place] = span
    return kept


def _asks_the_same(a: Any, b: Any) -> bool:
    """Two rows that differ in their number alone."""
    side = number_side(a)
    return (
        side is not None
        and side == number_side(b)
        and [v for i, v in enumerate(a) if i != side] == [v for i, v in enumerate(b) if i != side]
    )


# ---- checks --------------------------------------------------------------------


def check_ranges(
    blocks: Mapping[str, FlowBlock], unused: tuple[str, ...], found: Problems, broken: set[str]
) -> None:
    """Every range that cannot be tried, with one fix."""
    rules: dict[str, list[str]] = {}
    for b in blocks.values():
        for side, _ in _RULES:
            if b.kind == "decide.hold" and side in b.inputs:
                rules.setdefault(b.inputs[side], []).append(side)
    counted = 0
    for b in blocks.values():
        block = get_block(b.kind)
        if block is None:
            continue
        for name, span in b.tries.items():
            where = f"try.{name}"
            drop = ({"op": "set_try", "id": b.id, "field": name, "low": None, "high": None},)

            def say(
                code: str,
                message: Words,
                fix: Words,
                edits: tuple[dict[str, Any], ...] = (),
                at: tuple[str, str] = (b.id, where),
            ) -> None:
                found.add(code, at[0], at[1], message, fix, edits=edits)

            if b.id not in unused:
                counted += 1
                if counted > MAX_RANGES:
                    say(
                        "too_many_ranges",
                        Words(
                            f"The lab tries at most {MAX_RANGES} values of one strategy.",
                            f"Το εργαστήριο δοκιμάζει το πολύ {MAX_RANGES} τιμές μιας στρατηγικής.",
                        ),
                        Words("Take this range away.", "Αφαιρέστε αυτό το εύρος."),
                        drop,
                    )
                    continue
            value = value_of(block, b.set, name)
            if value is None:
                if b.id not in broken:
                    say(
                        "nothing_to_try",
                        Words(
                            "This range is about a number the block does not have.",
                            "Αυτό το εύρος αφορά έναν αριθμό που το μπλοκ δεν έχει.",
                        ),
                        Words("Take this range away.", "Αφαιρέστε αυτό το εύρος."),
                        drop,
                    )
                continue
            if len(rules.get(b.id, ())) > 1:
                say(
                    "range_in_two_rules",
                    Words(
                        "This rule decides both buying and selling, so the lab cannot try one "
                        "value of it.",
                        "Αυτός ο κανόνας αποφασίζει και αγορά και πώληση, άρα το εργαστήριο δεν "
                        "μπορεί να δοκιμάσει μία τιμή του.",
                    ),
                    Words(
                        "Use one rule to buy and another to sell.",
                        "Βάλτε έναν κανόνα για αγορά και άλλον για πώληση.",
                    ),
                )
                continue
            _check_span(block, b, name, span, value, say)


def _check_span(
    block: Block,
    b: FlowBlock,
    name: str,
    span: list[float],
    value: float,
    say: Callable[..., None],
) -> None:
    low, high = span
    whole = name in _plain_ones(block) and _is_whole(block, name)
    if low >= high:
        say(
            "empty_range",
            Words(
                "The lowest value to try must be below the highest.",
                "Η χαμηλότερη τιμή για δοκιμή πρέπει να είναι κάτω από την υψηλότερη.",
            ),
            Words("Change one of the two.", "Αλλάξτε μία από τις δύο."),
        )
    elif whole and not (float(low).is_integer() and float(high).is_integer()):
        say(
            "range_not_whole",
            Words(
                "This setting takes whole numbers, so its range does too.",
                "Αυτή η ρύθμιση δέχεται ακέραιους αριθμούς, άρα και το εύρος της.",
            ),
            Words("Write whole numbers.", "Γράψτε ακέραιους αριθμούς."),
        )
    elif not low <= value <= high:
        say(
            "value_outside_range",
            Words(
                "The value of the block is outside the range to try.",
                "Η τιμή του μπλοκ είναι έξω από το εύρος για δοκιμή.",
            ),
            Words("Make the range hold it.", "Κάντε το εύρος να την περιέχει."),
            (
                {
                    "op": "set_try",
                    "id": b.id,
                    "field": name,
                    "low": min(low, value),
                    "high": max(high, value),
                },
            ),
        )
    elif not all(_allowed(block, b, name, int(v) if whole else v) for v in span):
        say(
            "range_too_wide",
            Words(
                "The setting does not allow every value in this range.",
                "Η ρύθμιση δεν επιτρέπει κάθε τιμή αυτού του εύρους.",
            ),
            Words("Choose a narrower range.", "Επιλέξτε μικρότερο εύρος."),
        )


def _is_whole(block: Block, name: str) -> bool:
    return block.Settings.model_fields[name].annotation is int


def _allowed(block: Block, b: FlowBlock, name: str, value: float) -> bool:
    if name not in _plain_ones(block):
        return True  # A number in a condition has no bounds.
    settings = {**b.set, name: value}
    try:
        block.Settings.model_validate(settings)
    except PydanticValidationError:
        return False
    return not any(p.field == name for p in block.problems(settings, b.inputs))


# ---- to and from version 1 rules -------------------------------------------------


def _rule_places(settings: Mapping[str, Any], root: str) -> dict[str, str]:
    """The path of each row to its place under ``root`` in a version 1 spec."""
    places: dict[str, str] = {}
    top = conditions.form_of(settings)
    stack = [] if top is None else [(top[0], top[0], top[1], root)]
    while stack:
        path, form, value, at = stack.pop()
        if form == "is":
            places[path] = at
        elif form == "not":
            stack.append((path, *conditions.part_of(value), f"{at}.condition"))
        else:
            for i, row in enumerate(value):
                form_, value_ = conditions.part_of(row)
                stack.append((f"{path}[{i}]", form_, value_, f"{at}.conditions[{i}]"))
    return places


def tunables(
    blocks: Mapping[str, FlowBlock],
    used: Mapping[str, Node],
    indicators: list[dict[str, Any]],
    hold: Places,
) -> list[dict[str, Any]]:
    """The ranges of the used blocks as version 1 tunables: measures first,
    then the buy rule, the sell rule and the stops. Only for a document whose
    ranges passed :func:`check_ranges`."""
    out: list[dict[str, Any]] = []

    def add(path: str, span: list[float]) -> None:
        out.append({"path": path, "low": span[0], "high": span[1]})

    for i, ind in enumerate(indicators):
        if ind["id"] in used:
            for name, span in blocks[ind["id"]].tries.items():
                add(f"indicators[{i}].{name}", span)
    for node in (n for n in used.values() if n.block.kind == "decide.hold"):
        for side, root in _RULES:
            rule = node.inputs.get(side)
            if rule is None or not (spans := blocks[rule.id].tries):
                continue
            settings = blocks[rule.id].set
            rows, places = rows_of(settings), _rule_places(settings, root)
            for path, place in places.items():
                if path in spans:
                    end = "left" if number_side(rows[path]) == 0 else "right"
                    add(f"{place}.{end}.value", spans[path])
        for name, span in blocks[node.id].tries.items():
            add(".".join(hold[name]), span)
    return out


def open_tunables(
    raw: Any,
    spec: Mapping[str, Any],
    blocks: list[dict[str, Any]],
    roles: Mapping[str, str],
    hold: Places,
) -> bool:
    """Put the tunables of a version 1 spec on the opened ``blocks``.
    ``False`` when one of them has no block to sit on."""
    if not raw:
        return True
    by_id = {b["id"]: b for b in blocks}
    where: dict[str, tuple[dict[str, Any], str]] = {}
    measures = spec.get("indicators")
    for i, ind in enumerate(measures if isinstance(measures, list) else []):
        ind_id = ind.get("id") if isinstance(ind, dict) else None
        block = by_id.get(ind_id) if isinstance(ind_id, str) else None
        known = get_block(block["kind"]) if block is not None else None
        if block is not None and known is not None and known.lane == "measure":
            for name in _plain_ones(known):
                where[f"indicators[{i}].{name}"] = (block, name)
    for role, root in _RULES:
        block = by_id.get(roles[role])
        if block is None:
            continue
        rows = rows_of(block.get("set", {}))
        for path, place in _rule_places(block.get("set", {}), root).items():
            if (side := number_side(rows[path])) is not None:
                where[f"{place}.{'left' if side == 0 else 'right'}.value"] = (block, path)
    if (block := by_id.get(roles["hold"])) is not None:
        for name, place in hold.items():
            where[".".join(place)] = (block, name)
    whole = True
    for item in raw if isinstance(raw, list) else [None]:
        found = where.get(str(item.get("path"))) if isinstance(item, dict) else None
        ends = [item.get("low"), item.get("high")] if isinstance(item, dict) else []
        span = [float(v) for v in ends if conditions.is_number(v)]
        if found is None or len(span) != 2:
            whole = False
            continue
        found[0].setdefault("try", {})[found[1]] = span
    return whole


def ranges_meaning(b: FlowBlock, inputs: Mapping[str, str]) -> Iterator[tuple[str, list[float]]]:
    """The ranges as plain data. A condition is known by what it asks and not
    by its place, so the order of the rows does not count."""
    rows = rows_of(b.set)
    for name, span in b.tries.items():
        what = conditions.meaning({"is": rows[name]}, inputs) if name in rows else name
        yield (str(what), [float(v) for v in span])
