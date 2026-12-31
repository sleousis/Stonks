"""The server's answer to "is this strategy right?" (REQ-FLOW-DOC-3, -5, -7).

:func:`check` takes any JSON and never raises. It returns every problem at
once, and, when nothing is missing, the version 1 rule spec the strategy runs
as. Size comes first, so a hostile document is refused before it is walked
(REQ-FLOW-LIMIT-1).
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cached_property
from typing import Any

from pydantic import ValidationError as PydanticValidationError

from stonks.core.interval import Interval
from stonks.strategies.flow.base import Block, Input
from stonks.strategies.flow.document import (
    MAX_BLOCKS,
    MAX_BYTES,
    MAX_CONNECTIONS,
    MAX_NESTING,
    FlowBlock,
    FlowDocument,
    free_id,
)
from stonks.strategies.flow.problems import Problem, Problems
from stonks.strategies.flow.ranges import check_ranges
from stonks.strategies.flow.registry import block_registry, get_block
from stonks.strategies.flow.rules_v1 import compile_rules
from stonks.strategies.flow.types import TYPE_WORDS, FlowType
from stonks.strategies.flow.words import Words, listed
from stonks.strategies.rules.spec import RuleSpec

HOLDINGS = "targets"

_REMOVE_IT = Words("Remove it.", "Αφαιρέστε το.")


@dataclass(frozen=True)
class Check:
    """What :func:`check` found."""

    document: FlowDocument | None
    problems: tuple[Problem, ...]
    #: The rules it runs as, or ``None`` while it cannot be tested.
    rules: RuleSpec | None = None
    #: Blocks that do not reach Holdings.
    unused: tuple[str, ...] = ()
    #: Unused blocks that the version 1 rules have no place for.
    left_out: tuple[str, ...] = ()
    #: Blocks that are switched off.
    off: tuple[str, ...] = ()
    #: Blocks one switch can take out: nothing that is on needs them.
    optional: tuple[str, ...] = ()

    @property
    def refused(self) -> list[Problem]:
        return [p for p in self.problems if p.weight == "refused"]

    @property
    def ready(self) -> bool:
        return self.rules is not None


def check(raw: Any) -> Check:
    too_large = list(_size_problems(raw))
    if too_large:
        return Check(None, tuple(too_large))
    found = Problems()
    document = _parse(raw, found)
    if document is None:
        return Check(None, tuple(found.items))
    graph = _Wiring(document)
    _check_interval(document, found)
    _check_blocks(graph, found)
    _check_connections(graph, found)
    _check_holdings(graph, found)
    if any(p.weight == "refused" for p in found.items):
        return Check(document, tuple(found.items))
    off = tuple(b.id for b in document.blocks if b.off)
    optional = tuple(i for i in graph.blocks if _optional(graph, i))
    # What is off is not checked: it runs as if it were not there.
    found.items = [p for p in found.items if not (p.blocks and p.blocks[0] in off)]
    _check_off(graph, found)
    whole, graph = graph, _Wiring(document.switched_on())
    _check_inputs(graph, found, whole)
    _check_behind(graph, found)
    _check_pace(document, graph, found)
    unused = graph.unused if graph.holdings else ()
    check_ranges(graph.blocks, unused, found, {p.blocks[0] for p in found.items if p.blocks})
    items = [p.lighter() if p.blocks and p.blocks[0] in unused else p for p in found.items]
    if not any(p.code == "off_but_needed" for p in items):
        items += [_unused_problem(graph, i) for i in unused]
    if any(p.weight == "unfinished" for p in items):
        return Check(document, tuple(items), unused=unused, off=off, optional=optional)
    rules, problems, left_out = compile_rules(
        graph.document,
        unused=unused,
        broken={p.blocks[0] for p in found.items if p.blocks and p.weight != "warning"},
    )
    return Check(document, (*items, *problems), rules, unused, left_out, off, optional)


# ---- size and shape ----------------------------------------------------------


def _size_problems(raw: Any) -> Iterable[Problem]:
    found = Problems()

    def refuse(code: str, message: Words, fix: Words) -> list[Problem]:
        found.add(code, (), "", message, fix, weight="refused")
        return found.items

    if not isinstance(raw, dict):
        return refuse(
            "not_a_document",
            Words("This is not a strategy document.", "Αυτό δεν είναι έγγραφο στρατηγικής."),
            Words("Send a JSON object with blocks.", "Στείλτε ένα αντικείμενο JSON με μπλοκ."),
        )
    if _nesting(raw) > MAX_NESTING:
        return refuse(
            "too_deep",
            Words("This strategy is nested too deep.", "Η στρατηγική έχει πολύ βαθιά δομή."),
            Words("Use fewer groups inside groups.", "Βάλτε λιγότερες ομάδες μέσα σε ομάδες."),
        )
    if len(json.dumps(raw, ensure_ascii=False, default=str).encode("utf-8", "replace")) > MAX_BYTES:
        kb = MAX_BYTES // 1024
        refuse(
            "too_large",
            Words(
                f"This strategy is larger than {kb} kB.",
                f"Η στρατηγική είναι μεγαλύτερη από {kb} kB.",
            ),
            Words("Shorten the longest list or text.", "Μικρύνετε τη μεγαλύτερη λίστα ή κείμενο."),
        )
    blocks = raw.get("blocks")
    if not isinstance(blocks, list):
        return found.items
    if len(blocks) > MAX_BLOCKS:
        refuse(
            "too_many_blocks",
            Words(
                f"A strategy holds at most {MAX_BLOCKS} blocks, and this one has {len(blocks)}.",
                f"Μια στρατηγική χωρά το πολύ {MAX_BLOCKS} μπλοκ, και αυτή έχει {len(blocks)}.",
            ),
            Words("Remove blocks you do not need.", "Αφαιρέστε μπλοκ που δεν χρειάζεστε."),
        )
    wires = sum(
        len(b["in"]) for b in blocks if isinstance(b, dict) and isinstance(b.get("in"), dict)
    )
    if wires > MAX_CONNECTIONS:
        refuse(
            "too_many_connections",
            Words(
                f"A strategy holds at most {MAX_CONNECTIONS} connections, and this one has "
                f"{wires}.",
                f"Μια στρατηγική χωρά το πολύ {MAX_CONNECTIONS} συνδέσεις, και αυτή έχει {wires}.",
            ),
            Words("Remove connections you do not need.", "Αφαιρέστε συνδέσεις που δεν χρειάζεστε."),
        )
    return found.items


def _nesting(raw: Any) -> int:
    """How deep ``raw`` nests, without recursion. Stops past the limit."""
    deepest, stack = 0, [(raw, 1)]
    while stack:
        value, depth = stack.pop()
        deepest = max(deepest, depth)
        if deepest > MAX_NESTING:
            break
        children = (
            value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
        )
        stack.extend((c, depth + 1) for c in children if isinstance(c, dict | list))
    return deepest


_PART_WORDS: dict[str, Words] = {
    "format": Words("The document format", "Η μορφή του εγγράφου"),
    "version": Words("The document version", "Η έκδοση του εγγράφου"),
    "name": Words("The name", "Το όνομα"),
    "description": Words("The description", "Η περιγραφή"),
    "hypothesis": Words("The hypothesis", "Η υπόθεση"),
    "decides": Words("How often it decides", "Το πόσο συχνά αποφασίζει"),
    "blocks": Words("The list of blocks", "Η λίστα των μπλοκ"),
    "id": Words("The block's id", "Το αναγνωριστικό του μπλοκ"),
    "kind": Words("The block's kind", "Το είδος του μπλοκ"),
    "v": Words("The block's version", "Η έκδοση του μπλοκ"),
    "set": Words("The block's settings", "Οι ρυθμίσεις του μπλοκ"),
    "in": Words("The block's connections", "Οι συνδέσεις του μπλοκ"),
    "try": Words("The values to try", "Οι τιμές για δοκιμή"),
}


def _parse(raw: dict[str, Any], found: Problems) -> FlowDocument | None:
    try:
        return FlowDocument.model_validate(raw)
    except PydanticValidationError as exc:
        for err in exc.errors(include_url=False, include_context=True, include_input=False):
            loc = [str(p) for p in err["loc"] if p != "[key]"]
            block = ""
            if loc[0] == "blocks" and len(loc) > 1:
                block = _raw_id(raw["blocks"][int(loc[1])], int(loc[1]))
                loc = loc[2:] or ["blocks"]
            label = _PART_WORDS.get(loc[0], Words(f"“{loc[0]}”", f"«{loc[0]}»"))
            message, fix, _ = value_problem(err, label)
            found.add("bad_shape", block or (), ".".join(loc), message, fix, weight="refused")
        return None


def _raw_id(block: Any, index: int) -> str:
    found = block.get("id") if isinstance(block, dict) else None
    return found[:32] if isinstance(found, str) and found else f"#{index + 1}"


def value_problem(err: Mapping[str, Any], label: Words) -> tuple[Words, Words, Any]:
    """A pydantic error as ``(message, fix, value that repairs it)``."""
    ctx = err.get("ctx") or {}
    kind = err["type"]
    label = label.first_upper()
    bounds = {
        "greater_than_equal": ("ge", "must be at least {n}", "πρέπει να είναι τουλάχιστον {n}"),
        "less_than_equal": ("le", "must be at most {n}", "πρέπει να είναι το πολύ {n}"),
        "greater_than": ("gt", "must be more than {n}", "πρέπει να είναι πάνω από {n}"),
        "less_than": ("lt", "must be less than {n}", "πρέπει να είναι κάτω από {n}"),
    }
    if kind in bounds:
        key, en, el = bounds[kind]
        n = _short(ctx[key])
        closed = key in ("ge", "le")
        fix = (
            Words(f"Use {n}.", f"Βάλτε {n}.")
            if closed
            else Words("Choose a value inside the range.", "Επιλέξτε τιμή μέσα στα όρια.")
        )
        return (
            Words("{label} " + en + ".", "{label} " + el + ".").fill(label=label, n=n),
            fix,
            ctx[key] if closed else None,
        )
    if kind in ("missing", "too_short"):
        return (
            Words("{label} is empty.", "Λείπει: {label}.").fill(label=label),
            Words("Fill it in.", "Συμπληρώστε το."),
            None,
        )
    if kind == "extra_forbidden":
        return (
            Words("{label} does not belong here.", "{label} δεν ανήκει εδώ.").fill(label=label),
            _REMOVE_IT,
            None,
        )
    if kind in ("int_type", "int_from_float", "int_parsing"):
        return (
            Words(
                "{label} must be a whole number.", "{label} πρέπει να είναι ακέραιος αριθμός."
            ).fill(label=label),
            Words("Write a whole number.", "Γράψτε έναν ακέραιο αριθμό."),
            None,
        )
    if kind in ("float_type", "finite_number", "float_parsing"):
        return (
            Words("{label} must be a number.", "{label} πρέπει να είναι αριθμός.").fill(
                label=label
            ),
            Words("Write a number.", "Γράψτε έναν αριθμό."),
            None,
        )
    if kind == "string_too_long":
        n = ctx["max_length"]
        return (
            Words(
                "{label} is longer than {n} characters.",
                "{label} ξεπερνά τους {n} χαρακτήρες.",
            ).fill(label=label, n=n),
            Words("Shorten it.", "Μικρύνετέ το."),
            None,
        )
    if kind == "literal_error":
        return (
            Words(
                "{label} must be one of {options}.", "{label} πρέπει να είναι ένα από: {options}."
            ).fill(label=label, options=str(ctx.get("expected", "")).replace(" or ", ", ")),
            Words("Pick one of them.", "Επιλέξτε ένα από αυτά."),
            None,
        )
    return (
        Words(
            "{label} has a value that does not fit.", "{label} έχει τιμή που δεν ταιριάζει."
        ).fill(label=label),
        Words("Choose another value.", "Επιλέξτε άλλη τιμή."),
        None,
    )


def _short(value: Any) -> str:
    return f"{value:g}" if isinstance(value, float) else str(value)


# ---- the wiring ----------------------------------------------------------------


class _Wiring:
    """A document's blocks by id, with what feeds what. The first block wins
    when two share an id (that is a problem of its own)."""

    def __init__(self, document: FlowDocument) -> None:
        self.document = document
        self.blocks: dict[str, FlowBlock] = {}
        for b in document.blocks:
            self.blocks.setdefault(b.id, b)

    def defined(self, block_id: str) -> Block | None:
        b = self.blocks.get(block_id)
        return None if b is None else get_block(b.kind, b.v) or get_block(b.kind)

    def name(self, block_id: str) -> Words:
        block = self.defined(block_id)
        return block.name if block is not None else Words(block_id, block_id)

    @cached_property
    def holdings(self) -> list[str]:
        return [b.id for b in self.document.blocks if b.kind == HOLDINGS]

    @cached_property
    def unused(self) -> tuple[str, ...]:
        used: set[str] = set()
        stack = list(self.holdings)
        while stack:
            here = stack.pop()
            if here in used or here not in self.blocks:
                continue
            used.add(here)
            stack.extend(self.blocks[here].inputs.values())
        return tuple(i for i in self.blocks if i not in used)

    @cached_property
    def circle(self) -> tuple[str, ...]:
        """The blocks that feed each other in a circle, and only those."""
        left = {
            i: {s for s in b.inputs.values() if s in self.blocks} for i, b in self.blocks.items()
        }
        while True:
            fed = set().union(*left.values()) if left else set()
            free = {i for i, sources in left.items() if not sources or i not in fed}
            if not free:
                return tuple(left)
            left = {i: s - free for i, s in left.items() if i not in free}


def _check_interval(document: FlowDocument, found: Problems) -> None:
    try:
        Interval.parse(document.decides.interval)
    except (ValueError, TypeError):
        found.add(
            "bad_interval",
            (),
            "decides.interval",
            Words(
                f"Stonks has no candles of “{document.decides.interval}”.",
                f"Το Stonks δεν έχει κεριά «{document.decides.interval}».",
            ),
            Words("Use 1d for one day.", "Βάλτε 1d για μία ημέρα."),
            edits=({"op": "set_interval", "interval": "1d"},),
            weight="refused",
        )


def _check_blocks(graph: _Wiring, found: Problems) -> None:
    seen: set[str] = set()
    for b in graph.document.blocks:
        if b.id in seen:
            found.add(
                "duplicate_id",
                b.id,
                "id",
                Words(f"Two blocks are called “{b.id}”.", f"Δύο μπλοκ λέγονται «{b.id}»."),
                Words("Give one of them another id.", "Δώστε στο ένα άλλο αναγνωριστικό."),
                weight="refused",
            )
            continue
        seen.add(b.id)
        block = get_block(b.kind)
        if block is None:
            found.add(
                "unknown_kind",
                b.id,
                "kind",
                Words(
                    f"Stonks has no block of the kind “{b.kind}”.",
                    f"Το Stonks δεν έχει μπλοκ του είδους «{b.kind}».",
                ),
                Words("Pick a block from the Add list.", "Επιλέξτε μπλοκ από τη λίστα Προσθήκη."),
                weight="refused",
            )
            continue
        its_own = get_block(b.kind, b.v)
        if its_own is None:
            found.add(
                "unknown_version",
                b.id,
                "v",
                Words(
                    f"“{block.name.en}” has no version {b.v} here.",
                    f"Το «{block.name.el}» δεν έχει έκδοση {b.v} εδώ.",
                ),
                Words(f"Use version {block.version}.", f"Βάλτε την έκδοση {block.version}."),
                weight="refused",
            )
            continue
        _check_settings(b, its_own, found)


def _check_settings(b: FlowBlock, block: Block, found: Problems) -> None:
    bad: set[str] = set()
    try:
        block.Settings.model_validate(b.set)
    except PydanticValidationError as exc:
        for err in exc.errors(include_url=False, include_context=True, include_input=False):
            name = str(err["loc"][0]) if err["loc"] else ""
            if name in bad:
                continue
            bad.add(name)
            setting = block.settings.get(name)
            label = setting.label if setting else Words(f"“{name}”", f"«{name}»")
            message, fix, value = value_problem(err, label)
            unknown = err["type"] == "extra_forbidden"
            found.add(
                "unknown_setting" if unknown else "bad_setting",
                b.id,
                name,
                message,
                fix,
                edits=()
                if value is None
                else ({"op": "set_fields", "id": b.id, "set": {name: value}},),
                weight="refused" if unknown else "unfinished",
            )
    for p in block.problems(b.set, b.inputs):
        if p.field.split("[")[0] in bad:
            continue
        found.add(
            "bad_setting",
            b.id,
            p.field,
            p.message,
            p.fix,
            edits=({"op": "set_fields", "id": b.id, "set": dict(p.set)},) if p.set else (),
            weight=p.weight,
        )


def _check_connections(graph: _Wiring, found: Problems) -> None:
    for b in graph.blocks.values():
        block = graph.defined(b.id)
        if block is None:
            continue
        for name, source_id in b.inputs.items():
            into = block.input(name)
            if into is None:
                found.add(
                    "unknown_input",
                    b.id,
                    f"in.{name}",
                    Words(
                        f"“{block.name.en}” has nothing called “{name}” to connect to.",
                        f"Το «{block.name.el}» δεν έχει είσοδο «{name}».",
                    ),
                    _REMOVE_IT,
                    edits=({"op": "disconnect", "to": b.id, "input": name},),
                    weight="refused",
                )
                continue
            if source_id not in graph.blocks:
                found.add(
                    "missing_block",
                    b.id,
                    f"in.{name}",
                    Words(
                        f"“{into.label.en}” is connected to “{source_id}”, which does not exist.",
                        f"Το «{into.label.el}» συνδέεται με το «{source_id}», που δεν υπάρχει.",
                    ),
                    Words("Connect another block.", "Συνδέστε άλλο μπλοκ."),
                    weight="refused",
                )
                continue
            source = graph.defined(source_id)
            if source is not None and into.takes not in source.outputs:
                _refuse_connection(graph, b, into, source_id, source, found)
    circle = graph.circle
    if circle:
        found.add(
            "loop",
            circle,
            "in",
            Words(
                "{names} feed each other in a circle.",
                "Τα μπλοκ {names} τροφοδοτούν το ένα το άλλο σε κύκλο.",
            ).fill(names=listed([graph.name(i) for i in circle])),
            Words("Remove one of these connections.", "Αφαιρέστε μία από αυτές τις συνδέσεις."),
            weight="refused",
        )


def _refuse_connection(
    graph: _Wiring, b: FlowBlock, into: Input, source_id: str, source: Block, found: Problems
) -> None:
    """Why two blocks do not fit, and the block that would go between them
    (REQ-FLOW-WIRE-2)."""
    gives = (
        TYPE_WORDS[source.outputs[0]].gives
        if source.outputs
        else Words("gives nothing to connect", "δεν δίνει κάτι για σύνδεση")
    )
    message = Words(
        "{subject} {gives}. {into} {needs}.", "{subject} {gives}. {into} {needs}."
    ).fill(
        subject=source.subject,
        gives=gives,
        into=into.subject,
        needs=TYPE_WORDS[into.takes].needs,
    )
    between = _block_between(source.outputs, into.takes)
    if between is None:
        fix = Words("Connect another block.", "Συνδέστε άλλο μπλοκ.")
        edits: tuple[dict[str, Any], ...] = ()
    else:
        block, entry = between
        new_id = free_id(block.kind.rsplit(".", 1)[-1], set(graph.blocks))
        name = entry.name if entry is not None else source_id
        settings = block.settings_between(name, source)
        fix = block.offer
        edits = (
            {
                "op": "add_block",
                "block": {
                    "id": new_id,
                    "kind": block.kind,
                    "in": {name: source_id},
                    **({"set": settings} if settings else {}),
                },
            },
            {"op": "connect", "to": b.id, "input": into.name, "from": new_id},
        )
    found.add(
        "does_not_fit",
        (b.id, source_id),
        f"in.{into.name}",
        message,
        fix,
        edits=edits,
        weight="refused",
    )


def _block_between(
    gives: tuple[FlowType, ...], takes: FlowType
) -> tuple[Block, Input | None] | None:
    """The simplest offered block that reads one of ``gives`` and gives
    ``takes``, with the input to use (``None``: an input of its own)."""
    fits: list[tuple[int, Block, Input | None]] = []
    for block in block_registry().values():
        if not block.offered or takes not in block.outputs:
            continue
        entry = next((i for i in block.inputs if i.takes in gives), None)
        if entry is not None or (block.named_inputs is not None and block.named_inputs in gives):
            fits.append((sum(i.required for i in block.inputs), block, entry))
    if not fits:
        return None
    _, block, entry = min(fits, key=lambda f: f[0])
    return block, entry


def _check_holdings(graph: _Wiring, found: Problems) -> None:
    if len(graph.holdings) > 1:
        found.add(
            "several_holdings",
            tuple(graph.holdings),
            "kind",
            Words(
                f"A strategy has one Holdings block, and this one has {len(graph.holdings)}.",
                f"Μια στρατηγική έχει ένα μπλοκ Θέσεις, και αυτή έχει {len(graph.holdings)}.",
            ),
            Words("Keep one of them.", "Κρατήστε ένα από αυτά."),
            edits=tuple({"op": "remove_block", "id": i} for i in graph.holdings[1:]),
            weight="refused",
        )
    if not graph.holdings:
        found.add(
            "no_holdings",
            (),
            "blocks",
            Words(
                "This strategy does not say what to hold.",
                "Η στρατηγική δεν λέει τι να κρατά.",
            ),
            Words("Add Holdings.", "Προσθέστε το μπλοκ Θέσεις."),
            edits=(
                {
                    "op": "add_block",
                    "block": {"id": free_id("out", set(graph.blocks)), "kind": HOLDINGS},
                },
            ),
        )


def _readers(graph: _Wiring, block_id: str) -> list[tuple[FlowBlock, Input | None]]:
    """The blocks that are on and read ``block_id``, with the input they read
    it through (``None``: a name of a condition, which cannot do without)."""
    out: list[tuple[FlowBlock, Input | None]] = []
    for b in graph.blocks.values():
        if b.off:
            continue
        block = graph.defined(b.id)
        assert block is not None  # an unknown kind was refused
        for name, source in b.inputs.items():
            if source == block_id:
                out.append((b, next((i for i in block.inputs if i.name == name), None)))
    return out


def _optional(graph: _Wiring, block_id: str) -> bool:
    """Whether the strategy works without the block (REQ-FLOW-WIRE-6)."""
    readers = _readers(graph, block_id)
    return bool(readers) and all(i is not None and not i.required for _, i in readers)


def _check_off(graph: _Wiring, found: Problems) -> None:
    """A block that is off and that another one cannot do without."""
    for b in graph.blocks.values():
        if not b.off:
            continue
        needed = next(
            (r for r, i in _readers(graph, b.id) if i is None or i.required),
            b if b.kind == HOLDINGS else None,
        )
        if needed is None:
            continue
        found.add(
            "off_but_needed",
            b.id,
            "off",
            Words(
                "“{name}” is off, and “{reader}” cannot do without it.",
                "Το «{name}» είναι κλειστό, και το «{reader}» δεν γίνεται χωρίς αυτό.",
            ).fill(name=graph.name(b.id), reader=graph.name(needed.id)),
            Words("Switch it on.", "Ανοίξτε το."),
            edits=({"op": "set_off", "id": b.id, "off": False},),
        )


#: Said before a strategy that decides within the day goes on trial
#: (REQ-FLOW-TEST-6).
SLOWER = Words(
    "The daily trading run decides once a day, after the close. It will not trade this strategy "
    "at the pace you test.",
    "Ο καθημερινός κύκλος συναλλαγών αποφασίζει μία φορά την ημέρα, μετά το κλείσιμο. Δεν θα "
    "κάνει συναλλαγές με τον ρυθμό που δοκιμάζετε.",
)


def slower_than_tested(interval: str) -> bool:
    """Whether the daily trading run decides less often than ``interval``."""
    return Interval.parse(interval).is_intraday


def _check_pace(document: FlowDocument, graph: _Wiring, found: Problems) -> None:
    interval = document.decides.interval
    if slower_than_tested(interval):
        found.add(
            "daily_run_is_slower",
            (),
            "decides.interval",
            SLOWER,
            Words("Use the daily version.", "Χρησιμοποιήστε την ημερήσια εκδοχή."),
            edits=({"op": "set_interval", "interval": "1d"},),
            weight="warning",
        )
    if interval == "1d":
        return
    for b in graph.blocks.values():
        if b.set.get("every") is not None and b.kind.startswith("measure."):
            found.add(
                "longer_needs_daily",
                b.id,
                "every",
                Words(
                    "“{name}” reads weekly or monthly candles, and only a strategy that decides "
                    "once a day can.",
                    "Το «{name}» διαβάζει εβδομαδιαία ή μηνιαία κεριά, και αυτό γίνεται μόνο σε "
                    "στρατηγική που αποφασίζει μία φορά την ημέρα.",
                ).fill(name=graph.name(b.id)),
                Words("Decide once a day.", "Απόφαση μία φορά την ημέρα."),
                edits=({"op": "set_interval", "interval": "1d"},),
            )


def _check_inputs(graph: _Wiring, found: Problems, whole: _Wiring) -> None:
    for b in graph.blocks.values():
        block = graph.defined(b.id)
        assert block is not None  # an unknown kind was refused
        for into in block.inputs:
            # one that is off was named already
            if into.required and into.name not in whole.blocks[b.id].inputs:
                fix, edits = _fill_input(graph, b, into)
                found.add(
                    "not_connected",
                    b.id,
                    f"in.{into.name}",
                    Words("{into} {needs}.", "{into} {needs}.").fill(
                        into=into.subject, needs=TYPE_WORDS[into.takes].needs
                    ),
                    fix,
                    edits=edits,
                )


def _check_behind(graph: _Wiring, found: Problems) -> None:
    """What a block asks of the blocks it reads, beside their type."""
    for b in graph.blocks.values():
        block = graph.defined(b.id)
        assert block is not None  # an unknown kind was refused
        sources = {name: graph.blocks[s] for name, s in b.inputs.items() if s in graph.blocks}
        for p in block.problems_behind(b.set, sources):
            on = sources[p.on].id if p.on else b.id
            found.add(
                "does_not_suit",
                tuple(dict.fromkeys((b.id, on))),
                p.field,
                p.message,
                p.fix,
                edits=({"op": "set_fields", "id": on, "set": dict(p.set)},) if p.set else (),
                weight=p.weight,
            )


def _fill_input(
    graph: _Wiring, b: FlowBlock, into: Input
) -> tuple[Words, tuple[dict[str, Any], ...]]:
    """Connect the one block that fits, or add the first one offered."""
    to = {"op": "connect", "to": b.id, "input": into.name}
    fitting = [
        i for i in graph.blocks if (d := graph.defined(i)) is not None and into.takes in d.outputs
    ]
    if len(fitting) == 1:
        name = graph.name(fitting[0])
        return (
            Words(f"Connect “{name.en}”.", f"Συνδέστε το «{name.el}»."),
            ({**to, "from": fitting[0]},),
        )
    if fitting:
        return Words("Connect one of your blocks.", "Συνδέστε ένα από τα μπλοκ σας."), ()
    new = next(d for d in block_registry().values() if d.offered and into.takes in d.outputs)
    new_id = free_id(new.kind.rsplit(".", 1)[-1], set(graph.blocks))
    return new.offer, (
        {"op": "add_block", "block": {"id": new_id, "kind": new.kind}},
        {**to, "from": new_id},
    )


def _unused_problem(graph: _Wiring, block_id: str) -> Problem:
    found = Problems()
    name = graph.name(block_id)
    found.add(
        "not_used",
        block_id,
        "",
        Words(
            f"“{name.en}” does not lead to Holdings, so it changes nothing.",
            f"Το «{name.el}» δεν οδηγεί στις Θέσεις, οπότε δεν αλλάζει τίποτα.",
        ),
        Words("Connect it or remove it.", "Συνδέστε το ή αφαιρέστε το."),
        weight="warning",
    )
    return found.items[0]
