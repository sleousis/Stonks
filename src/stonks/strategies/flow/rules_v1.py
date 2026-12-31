"""Blocks to a version 1 rule spec and back (REQ-FLOW-DOC-7, REQ-FLOW-MIG-1).

There is one engine: a drawn strategy runs on ``RuleStrategy``, exactly like a
rule draft. Opening a spec and compiling the result gives an equal spec.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from typing import Any

from stonks.core.interval import Interval
from stonks.strategies.flow import conditions
from stonks.strategies.flow.base import Node, RulesDraft
from stonks.strategies.flow.blocks.decide_hold import market_settings
from stonks.strategies.flow.blocks.decide_pairs import pair_settings
from stonks.strategies.flow.document import (
    DESCRIPTION_CHARS,
    HYPOTHESIS_CHARS,
    NAME_CHARS,
    FlowDocument,
    free_id,
)
from stonks.strategies.flow.measure import Measure
from stonks.strategies.flow.problems import Problem, Problems
from stonks.strategies.flow.ranges import open_tunables, tunables
from stonks.strategies.flow.registry import block_registry, block_versions, get_block
from stonks.strategies.flow.words import Words
from stonks.strategies.rules.spec import RuleSpec, RuleSpecError, validate_spec

#: What a version 1 spec holds at most.
MAX_MEASURES = 32
#: What a broken draft may bring, well inside the limits of a document.
_MAX_OPENED = 64

# ---- blocks to rules -----------------------------------------------------------


def compile_rules(
    document: FlowDocument, *, unused: Collection[str], broken: Collection[str]
) -> tuple[RuleSpec | None, tuple[Problem, ...], tuple[str, ...]]:
    """``(rules, problems, unused blocks with no place in the rules)`` of a
    document whose used blocks are all complete."""
    found = Problems()
    nodes = _nodes(document, skip=broken)
    used = {i: n for i, n in nodes.items() if i not in unused}
    lists = [i for i, n in used.items() if "names" in n.block.outputs]
    home = _home_list(used, lists)
    measures, left_out = [], [i for i in unused if i not in nodes]
    for i, node in nodes.items():
        if not any(t == "number" for t in node.block.outputs):
            if i in unused:
                left_out.append(i)
            continue
        reads = _lists_read(node)
        if i in used:
            if reads - {home}:
                _other_list(found, node)
            measures.append(node)
        elif reads == {home} and _all_kept(node, measures):
            measures.append(node)
        else:
            left_out.append(i)
    classes = nodes[home].settings.asset_classes if home in nodes else []
    kept, draft = _only_for(found, measures, used, home, classes, left_out), RulesDraft()
    measured = {n.id for n in kept}
    for node in used.values():
        if node.id in measured:
            continue
        if not node.block.into_rules(node, draft) and "yes_no" not in node.block.outputs:
            _cannot_run(found, node)
    indicators = []
    for node in kept:
        ind = node.block.indicator_of(node)
        if ind is None:
            _cannot_run(found, node)
        else:
            indicators.append({"id": node.id, **ind})
    indicators += draft.indicators
    if found.items:
        return None, tuple(found.items), tuple(left_out)
    spec = {
        "version": 1,
        "name": document.name,
        "description": document.description,
        "hypothesis": document.hypothesis,
        "interval": document.decides.interval,
        "universe": draft.universe,
        "indicators": indicators,
        "entry": draft.entry,
        "exit": draft.exit,
        "exit_when_entry_false": draft.exit_when_entry_false,
        "rank": draft.rank,
        "sizing": draft.sizing,
        "risk": draft.risk,
        "regime": draft.regime,
        "tunables": tunables({b.id: b for b in document.blocks}, used, indicators, _HOLD),
        "breadth": draft.breadth,
        "schedule": draft.schedule,
        "pair": draft.pair,
    }
    try:
        return validate_spec(spec), (), tuple(left_out)
    except RuleSpecError as exc:
        # The blocks' own checks come first, so this is a block whose bounds
        # differ from version 1. Name it and never run a guess.
        for issue in exc.issues:
            if issue.path.startswith("indicators[") and issue.path.endswith(".period"):
                _too_far_back(found, indicators[int(issue.path[11 : issue.path.index("]")])]["id"])
            elif issue.path.endswith("].of"):
                _score_of_score(
                    found, indicators[int(issue.path[11 : issue.path.index("]")])]["id"]
                )
            else:
                _not_in_version_1(found, issue.path, indicators, used)
        return None, tuple(found.items), tuple(left_out)


def _nodes(document: FlowDocument, *, skip: Collection[str]) -> dict[str, Node]:
    """Every complete block with the blocks behind it, in document order."""
    raw = {b.id: b for b in document.blocks}
    made: dict[str, Node | None] = {}

    def node(block_id: str) -> Node | None:
        if block_id in made:
            return made[block_id]
        b = raw[block_id]
        block = get_block(b.kind, b.v)
        inputs = {name: node(source) for name, source in b.inputs.items()}
        whole = {name: n for name, n in inputs.items() if n is not None}
        if block is None or block_id in skip or len(whole) < len(inputs):
            made[block_id] = None
        else:
            made[block_id] = Node(block_id, block, block.Settings.model_validate(b.set), whole)
        return made[block_id]

    return {b.id: n for b in document.blocks if (n := node(b.id)) is not None}


def _lists_read(node: Node) -> set[str]:
    """The lists of names whose prices ``node`` ends up reading."""
    found: set[str] = set()
    stack = list(node.inputs.values())
    while stack:
        n = stack.pop()
        if "names" in n.block.outputs:
            found.add(n.id)
        stack.extend(n.inputs.values())
    return found


def _all_kept(node: Node, measures: list[Node]) -> bool:
    kept = {n.id for n in measures}
    return all(n.id in kept for n in node.inputs.values() if "number" in n.block.outputs)


def _score_of_score(found: Problems, block_id: str) -> None:
    found.add(
        "score_of_score",
        block_id,
        "in.number",
        Words(
            "A score cannot compare another score.",
            "Μια βαθμολογία δεν μπορεί να συγκρίνει άλλη βαθμολογία.",
        ),
        Words("Connect a measure to it.", "Συνδέστε της μια μέτρηση."),
    )


def _too_far_back(found: Problems, block_id: str) -> None:
    found.add(
        "too_far_back",
        block_id,
        "period",
        Words(
            "That many weeks or months reach back further than a test can read.",
            "Τόσες εβδομάδες ή μήνες φτάνουν πιο πίσω από όσο μπορεί να διαβάσει μια δοκιμή.",
        ),
        Words("Use a shorter length.", "Βάλτε μικρότερη διάρκεια."),
    )


def nodes_of(document: FlowDocument, *, skip: Collection[str]) -> dict[str, Node]:
    """Every complete block of ``document`` with the blocks behind it, in
    document order, leaving out ``skip`` and every block that reads one."""
    return _nodes(document, skip=skip)


def _home_list(used: Mapping[str, Node], lists: list[str]) -> str:
    """The list the strategy holds names from. Any other is a problem."""
    for node in used.values():
        for into in node.block.inputs:
            if into.takes == "names" and into.name in node.inputs:
                return node.inputs[into.name].id
    return lists[0] if lists else ""


def _other_list(found: Problems, node: Node) -> None:
    found.add(
        "another_list",
        node.id,
        "in.prices",
        Words(
            f"“{node.block.name.en}” reads another list of stocks than Hold.",
            f"Το «{node.block.name.el}» διαβάζει άλλη λίστα τίτλων από την Κράτηση.",
        ),
        Words("Connect both to the same list.", "Συνδέστε και τα δύο στην ίδια λίστα."),
    )


def _only_for(
    found: Problems,
    measures: list[Node],
    used: Mapping[str, Node],
    home: str,
    classes: list[str],
    left_out: list[str],
) -> list[Node]:
    """The measures the rules can hold: used ones first, up to the limit."""
    kept: list[Node] = []
    room = MAX_MEASURES - sum(n.id in used for n in measures)
    measures = sorted(measures, key=lambda n: "score" in n.block.outputs)  # after what it reads
    for node in measures:
        only = node.block.only_for
        fits = only is None or only in classes
        if node.id not in used:
            if fits and room > 0 and _all_kept(node, kept):
                room -= 1
                kept.append(node)
            else:
                left_out.append(node.id)
            continue
        if not fits:
            found.add(
                "only_stocks",
                node.id,
                "in.prices",
                Words(
                    f"“{node.block.name.en}” exists only for stocks.",
                    f"Το «{node.block.name.el}» υπάρχει μόνο για μετοχές.",
                ),
                Words("Add stocks to the list.", "Προσθέστε μετοχές στη λίστα."),
                edits=(
                    {
                        "op": "set_fields",
                        "id": home,
                        "set": {"asset_classes": [*classes, only]},
                    },
                ),
            )
        kept.append(node)
    used_kept = [n for n in kept if n.id in used]
    for node in used_kept[MAX_MEASURES:]:
        found.add(
            "too_many_measures",
            node.id,
            "",
            Words(
                f"A strategy uses at most {MAX_MEASURES} measures, and “{node.block.name.en}” is "
                "one too many.",
                f"Μια στρατηγική χρησιμοποιεί το πολύ {MAX_MEASURES} μετρήσεις, και το "
                f"«{node.block.name.el}» περισσεύει.",
            ),
            Words("Remove a measure.", "Αφαιρέστε μια μέτρηση."),
        )
    return kept


def _cannot_run(found: Problems, node: Node) -> None:
    found.add(
        "cannot_run_yet",
        node.id,
        "kind",
        Words(
            f"“{node.block.name.en}” cannot run in a test yet.",
            f"Το «{node.block.name.el}» δεν μπορεί ακόμη να τρέξει σε δοκιμή.",
        ),
        Words("Use another block in its place.", "Βάλτε άλλο μπλοκ στη θέση του."),
    )


def _not_in_version_1(
    found: Problems, path: str, indicators: list[dict[str, Any]], used: Mapping[str, Node]
) -> None:
    if path.startswith("indicators["):
        block_id = indicators[int(path[11 : path.index("]")])]["id"]
    else:
        wanted = "picks" if path.split(".")[0] != "universe" else "names"
        block_id = next((i for i, n in used.items() if wanted in n.block.outputs), "")
    name = used[block_id].block.name if block_id in used else Words(block_id, block_id)
    found.add(
        "cannot_run_yet",
        block_id or (),
        "",
        Words(
            f"“{name.en}” has settings a test cannot run yet.",
            f"Το «{name.el}» έχει ρυθμίσεις που δεν μπορούν ακόμη να τρέξουν σε δοκιμή.",
        ),
        Words("Change its settings.", "Αλλάξτε τις ρυθμίσεις του."),
    )


# ---- rules to blocks -----------------------------------------------------------


@dataclass(frozen=True)
class Opened:
    """A version 1 spec as blocks."""

    document: FlowDocument
    #: Parts of an unfinished spec that no block can hold, as dotted paths.
    left_out: tuple[str, ...] = ()


#: The blocks every version 1 strategy has, and the ids they get.
ROLES: tuple[str, ...] = ("names", "buy", "sell", "hold", "size", "out")
#: The blocks some have besides, and the ids they get.
EXTRA_ROLES: tuple[str, ...] = ("asks", "breadth", "schedule")
#: Written into a spec for the record. No block holds them.
_RECORDS = ("blocks", "off")

#: ``sizing.own`` of the rules to its block.
_OWN_SIZES = {
    "volatility": "size.volatility",
    "stop": "size.stop",
    "score": "size.score",
}
#: Setting of ``decide.hold`` to its place in a version 1 spec.
_HOLD: dict[str, tuple[str, str]] = {
    "most": ("sizing", "max_positions"),
    "new_at_once": ("sizing", "top_k"),
    "stop_loss": ("risk", "stop_loss_pct"),
    "take_profit": ("risk", "take_profit_pct"),
    "trail_by_volatility": ("risk", "trailing_stop_vol_multiple"),
    "trail_by_moves": ("risk", "trailing_stop_atr_multiple"),
    "trail_period": ("risk", "trailing_stop_period"),
}


def open_rules(
    raw: Any, *, made_on: str | None = None, roles: Mapping[str, str] | None = None
) -> Opened:
    """A version 1 rule spec as blocks. A valid spec comes back whole. An
    unfinished one opens with what can be read, and ``left_out`` names the
    rest. ``roles`` keeps the ids of blocks the person already has."""
    try:
        spec = validate_spec(raw).model_dump(mode="json")
    except RuleSpecError:
        spec = raw if isinstance(raw, dict) else {}
    return _Opener(spec, made_on, dict(roles or {})).open()


def _measures() -> dict[str, tuple[str, int]]:
    """Indicator of the rules to the kind and version of its block."""
    return {
        (b.reads_as() if isinstance(b, Measure) else kind.removeprefix("measure.")): (
            kind,
            b.version,
        )
        for kind in block_registry()
        if kind.startswith("measure.")
        for b in block_versions(kind)
    }


class _Opener:
    def __init__(self, spec: dict[str, Any], made_on: str | None, roles: dict[str, str]) -> None:
        self.spec = spec
        self.made_on = made_on
        self.left_out: list[str] = []
        self.blocks: list[dict[str, Any]] = []
        self.measures: list[dict[str, Any]] = []
        #: score id -> what it compares, and its place in the spec
        self.scored: dict[str, tuple[Any, str]] = {}
        self.roles = roles
        #: The Pairs settings of rules that trade a pair, when they say it all.
        self.pair = None if spec.get("pair") is None else pair_settings(spec)

    def _hidden(self) -> set[str]:
        """The measures a Pairs block brings with it."""
        gap = self.spec["rank"]["by"]
        return {gap, *(i["of"] for i in self.spec["indicators"] if i["id"] == gap)}

    def open(self) -> Opened:
        text = {
            "name": self._text("name", NAME_CHARS),
            "description": self._text("description", DESCRIPTION_CHARS),
            "hypothesis": self._text("hypothesis", HYPOTHESIS_CHARS),
        }
        interval = self._interval()
        known = set(RuleSpec.model_fields)
        self.left_out += [str(k)[:64] for k in self.spec if k not in known]
        if any(self.spec.get(k) for k in known - {"version", "interval", *_RECORDS, *text}):
            self._read_measures()
            self._read_rules()
        return Opened(
            FlowDocument.model_validate(
                {**text, "decides": {"interval": interval}, "blocks": self.blocks}
            ),
            tuple(self.left_out),
        )

    def _text(self, key: str, most: int) -> str:
        value = self.spec.get(key)
        if value is None:
            return ""
        if not isinstance(value, str):
            self.left_out.append(key)
            return ""
        if len(value) > most:
            self.left_out.append(key)
        return value[:most]

    def _interval(self) -> str:
        value = self.spec.get("interval", "1d")
        try:
            return Interval.parse(value).code
        except (ValueError, TypeError, AttributeError):
            self.left_out.append("interval")
            return "1d"

    def _part(self, key: str) -> dict[str, Any]:
        value = self.spec.get(key)
        if value is not None and not isinstance(value, dict):
            self.left_out.append(key)
        return value if isinstance(value, dict) else {}

    def _keep(
        self, kind: str, values: Mapping[str, Any], path: str, version: int | None = None
    ) -> dict[str, Any]:
        """The plain values that are settings of ``kind``. A value out of
        bounds stays, and the check points at it."""
        block = get_block(kind, version)
        assert block is not None
        kept: dict[str, Any] = {}
        for name, value in values.items():
            if value is None:
                continue
            if name in block.settings and _plain(value):
                kept[name] = value
            else:
                self.left_out.append(f"{path}.{name}"[:128])
        return kept

    def _read_measures(self) -> None:
        raw = self.spec.get("indicators")
        if raw is not None and not isinstance(raw, list):
            self.left_out.append("indicators")
        taken: set[str] = set()
        for i, ind in enumerate(raw if isinstance(raw, list) else []):
            path = f"indicators[{i}]"
            if self.pair is not None and isinstance(ind, dict) and ind.get("id") in self._hidden():
                continue  # the pair brings it
            named = _measures().get(str(ind.get("kind"))) if isinstance(ind, dict) else None
            kind, version = named or ("", 1)
            ind_id = ind.get("id") if isinstance(ind, dict) else None
            if (
                not conditions.is_id(ind_id)
                or ind_id in taken
                or named is None
                or len(taken) >= _MAX_OPENED
            ):
                self.left_out.append(path)
                continue
            taken.add(str(ind_id))
            settings = {k: v for k, v in ind.items() if k not in ("id", "kind")}
            of = settings.pop("of", None) if kind == "measure.score" else None
            self.measures.append(
                {
                    "id": ind_id,
                    "kind": kind,
                    "v": version,
                    "set": self._keep(kind, settings, path, version),
                }
            )
            if of is not None:
                self.scored[str(ind_id)] = (of, path)
        if self.pair is not None:
            self.roles["hold"] = str(self.spec["rank"]["by"]).removesuffix("_gap")
        for role in (*ROLES, *EXTRA_ROLES):
            self.roles[role] = free_id(self.roles.get(role, role), taken)
            taken.add(self.roles[role])

    def _read_rules(self) -> None:
        ids = {m["id"] for m in self.measures}
        roles = self.roles
        names = self._names()
        for m in self.measures:
            if m["kind"] != "measure.score":
                m["in"] = {"prices": roles["names"]}
                continue
            of, path = self.scored.get(m["id"], (None, ""))
            if isinstance(of, str) and of in ids:
                m["in"] = {"number": of}
            else:
                m["in"] = {}
                self.left_out.append(f"{path}.of")
        if self.pair is not None:
            hold = {
                "id": roles["hold"],
                "kind": "decide.pairs",
                "set": self._keep("decide.pairs", self.pair, "pair"),
                "in": {"names": roles["names"]},
            }
            out = {"id": roles["out"], "kind": "targets", "in": {"weights": roles["size"]}}
            self.blocks = [names, *self.measures, hold, self._size(ids), out]
            return
        if self.spec.get("pair") is not None:
            self.left_out.append("pair")
        buy = self._when("buy", "entry", ids)
        sell = self._when("sell", "exit", ids) if self.spec.get("exit") is not None else None
        hold_in = {"names": roles["names"], "buy": roles["buy"]}
        if sell is not None:
            hold_in["sell"] = roles["sell"]
        gate = self._breadth(ids)
        if gate:
            hold_in["market"] = roles["breadth"]
        schedule = self._schedule()
        if schedule is not None:
            hold_in["days"] = roles["schedule"]
        rank = self._part("rank")
        by = rank.get("by")
        if isinstance(by, str) and by in ids:
            hold_in["rank"] = by
        elif by is not None:
            self.left_out.append("rank.by")
        hold = {
            "id": roles["hold"],
            "kind": "decide.hold",
            "set": self._hold(rank),
            "in": hold_in,
        }
        size = self._size(ids)
        out = {"id": roles["out"], "kind": "targets", "in": {"weights": roles["size"]}}
        blocks = [names, *self.measures, buy, sell, *gate, schedule, hold, size, out]
        self.blocks = [b for b in blocks if b is not None]
        if not open_tunables(self.spec.get("tunables"), self.spec, self.blocks, roles, _HOLD):
            self.left_out.append("tunables")

    def _size(self, ids: set[str]) -> dict[str, Any]:
        """Equal parts, or the block of the sizes the rules work out."""
        sizing = self._part("sizing")
        values: dict[str, Any] = {"share": sizing.get("allocation")}
        reads = {"picks": self.roles["hold"]}
        own = sizing.get("own")
        kind = _OWN_SIZES.get(str(own.get("kind"))) if isinstance(own, dict) else None
        if kind is None or not isinstance(own, dict):
            if own is not None:
                self.left_out.append("sizing.own")
            kind = "size.equal"
        else:
            settings: dict[str, Any] = {str(k): v for k, v in own.items() if k != "kind"}
            values["most_in_one"] = settings.pop("cap", None)
            by = settings.pop("by", None)
            if isinstance(by, str) and by in ids:
                reads["score"] = by
            elif by is not None:
                self.left_out.append("sizing.own.by")
            values |= settings
        return {
            "id": self.roles["size"],
            "kind": kind,
            "set": self._keep(kind, values, "sizing"),
            "in": reads,
        }

    def _names(self) -> dict[str, Any]:
        universe = self._part("universe")
        tickers = universe.get("tickers")
        stored = universe.get("universe_id")
        if stored is not None and tickers is None:
            kind = "names.stored"
            universe = {k: v for k, v in universe.items() if k != "universe_id"}
            universe["universe"] = stored
        else:
            kind = "names.daily_run" if tickers is None else "names.typed"
        settings = self._keep(kind, universe, "universe")
        if tickers is not None and self.made_on is not None:
            settings["made_on"] = self.made_on
        return {"id": self.roles["names"], "kind": kind, "set": settings}

    def _breadth(self, ids: set[str]) -> list[dict[str, Any]]:
        """The share of names that must say yes, and what they are asked."""
        part = self._part("breadth")
        if not part:
            return []
        asks = self._when("asks", "breadth", ids, part.get("condition"))
        share = {
            "id": self.roles["breadth"],
            "kind": "decide.share",
            "set": self._keep("decide.share", {"at_least": part.get("at_least")}, "breadth"),
            "in": {"says": asks["id"]},
        }
        return [asks, share]

    def _schedule(self) -> dict[str, Any] | None:
        every = self.spec.get("schedule")
        if every is None:
            return None
        return {
            "id": self.roles["schedule"],
            "kind": "decide.schedule",
            "set": self._keep("decide.schedule", {"every": every}, "schedule"),
        }

    def _when(self, role: str, key: str, ids: set[str], raw: Any = None) -> dict[str, Any]:
        raw = self.spec.get(key) if raw is None else raw
        settings = conditions.from_rule(raw) if raw is not None else {}
        if settings is None:
            self.left_out.append(key)
            settings = {}
        reads = [name for name in conditions.names_read(settings) if name in ids]
        return {
            "id": self.roles[role],
            "kind": "decide.when",
            "set": settings,
            "in": {name: name for name in reads},
        }

    def _hold(self, rank: dict[str, Any]) -> dict[str, Any]:
        order = rank.get("order")
        values: dict[str, Any] = {
            "prefer": {"asc": "low", "desc": "high"}.get(order) if isinstance(order, str) else None,
            "sell_when_buy_stops": self.spec.get("exit_when_entry_false"),
        }
        for name, (part, key) in _HOLD.items():
            values[name] = self._part(part).get(key)
        values |= self._market()
        return self._keep("decide.hold", values, "hold")

    def _market(self) -> dict[str, Any]:
        """The market filter's Hold settings from a regime gate
        (REQ-STRAT-STUDIO-21). A gate the settings cannot say exactly is
        named in ``left_out``."""
        gate = self.spec.get("regime")
        if gate is None:
            return {}
        found = market_settings(gate)
        if found is None:
            self.left_out.append("regime")
            return {}
        return found


def _plain(value: Any) -> bool:
    """A value a setting can hold: a scalar or a list of them, as JSON."""
    items = value if isinstance(value, list) else [value]
    if not all(isinstance(v, str | int | float | bool) for v in items):
        return False
    try:
        json.dumps(value, allow_nan=False)
    except ValueError:
        return False
    return True
