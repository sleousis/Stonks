"""The typed edits every editor sends (REQ-FLOW-API-3).

:func:`apply_edits` is the one function that changes a strategy document. It
takes all of the edits or none, and gives back the edits that undo them, so
the map, the step list, the API, MCP and an undo button all work the same way.
"""

from __future__ import annotations

import copy
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from stonks.strategies.flow.checking import Check, check
from stonks.strategies.flow.document import (
    DESCRIPTION_CHARS,
    HYPOTHESIS_CHARS,
    NAME_CHARS,
    BlockId,
    BlockKind,
    BlockView,
    FlowDocument,
    FlowView,
    Span,
    TryName,
    free_id,
)
from stonks.strategies.flow.problems import FlowRefused, Problems
from stonks.strategies.flow.ranges import moved
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.words import Words

#: One call changes at most this much.
MAX_EDITS = 500


class _Edit(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NewBlock(_Edit):
    """The block to add. Without an ``id`` the server picks one."""

    id: BlockId | None = None
    kind: BlockKind
    v: int | None = Field(default=None, ge=1, description="Default: the newest version.")
    set: dict[str, Any] = Field(default_factory=dict)
    inputs: dict[BlockId, BlockId] = Field(default_factory=dict, alias="in")
    tries: dict[TryName, Span] = Field(default_factory=dict, alias="try")
    off: bool = False


class AddBlock(_Edit):
    """Add a block, with its settings and connections."""

    op: Literal["add_block"]
    block: NewBlock
    at: int | None = Field(default=None, ge=0, description="Place in the list. Default: last.")


class RemoveBlock(_Edit):
    """Remove a block and every connection to it."""

    op: Literal["remove_block"]
    id: BlockId


class SetFields(_Edit):
    """Change settings of a block. ``null`` puts a setting back to its default."""

    op: Literal["set_fields"]
    id: BlockId
    set: dict[str, Any] = Field(min_length=1)


class Connect(_Edit):
    """Connect a block (``from``) to an input of another, in place of what
    was there."""

    op: Literal["connect"]
    to: BlockId
    input: BlockId
    source: BlockId = Field(alias="from")


class Disconnect(_Edit):
    """Take a connection off."""

    op: Literal["disconnect"]
    to: BlockId
    input: BlockId


class SetTry(_Edit):
    """Let the lab try a range of values of one setting, or of the number in
    one condition (``all[0]``). Leave out ``low`` and ``high`` to stop."""

    op: Literal["set_try"]
    id: BlockId
    field: TryName
    low: float | None = Field(default=None, allow_inf_nan=False)
    high: float | None = Field(default=None, allow_inf_nan=False)

    @model_validator(mode="after")
    def _both(self) -> SetTry:
        if (self.low is None) != (self.high is None):
            raise ValueError("give both low and high, or neither")
        return self


class SetOff(_Edit):
    """Switch a block off or on again. A block that is off keeps its settings
    and connections, and the strategy runs as if it were not there."""

    op: Literal["set_off"]
    id: BlockId
    off: bool


class UpgradeBlock(_Edit):
    """Move a block to the newest version of its maths. Until somebody does,
    a strategy keeps the version it was built on."""

    op: Literal["upgrade_block"]
    id: BlockId


class SetText(_Edit):
    """Change the name, the description or the hypothesis."""

    op: Literal["set_text"]
    name: str | None = Field(default=None, max_length=NAME_CHARS)
    description: str | None = Field(default=None, max_length=DESCRIPTION_CHARS)
    hypothesis: str | None = Field(default=None, max_length=HYPOTHESIS_CHARS)


class SetInterval(_Edit):
    """Change how often the strategy decides, such as ``1d``."""

    op: Literal["set_interval"]
    interval: str = Field(max_length=8)


class SetView(_Edit):
    """Move, colour or collapse a block. This never changes the strategy.
    ``null`` puts the block back where the layout would place it."""

    op: Literal["set_view"]
    id: BlockId
    view: BlockView | None


FlowEdit = Annotated[
    AddBlock
    | RemoveBlock
    | SetFields
    | SetTry
    | Connect
    | Disconnect
    | SetOff
    | UpgradeBlock
    | SetText
    | SetInterval
    | SetView,
    Field(discriminator="op"),
]

_ADAPTER: TypeAdapter[list[FlowEdit]] = TypeAdapter(list[FlowEdit])


def parse_edits(raw: Sequence[Any]) -> list[FlowEdit]:
    """Edits as plain JSON (a problem's fix, an undo list) as models."""
    return _ADAPTER.validate_python(list(raw))


@dataclass(frozen=True)
class FlowState:
    """A document and, beside it, its layout."""

    document: FlowDocument
    view: FlowView = field(default_factory=dict)


@dataclass(frozen=True)
class Applied:
    state: FlowState
    check: Check
    #: Edits that bring back the state before.
    undo: list[dict[str, Any]]


def apply_edits(state: FlowState, edits: Sequence[FlowEdit], *, today: str) -> Applied:
    """All of ``edits``, in order, or :class:`FlowRefused` and no change.
    ``today`` dates a list of names the edits typed."""
    found = Problems()
    draft = _Draft(state)
    for edit in edits[:MAX_EDITS]:
        draft.apply(edit, found)
    if len(edits) > MAX_EDITS:
        found.add(
            "too_many_edits",
            (),
            "",
            Words(
                f"One save takes at most {MAX_EDITS} changes.",
                f"Μια αποθήκευση δέχεται το πολύ {MAX_EDITS} αλλαγές.",
            ),
            Words("Save in smaller steps.", "Αποθηκεύστε σε μικρότερα βήματα."),
            weight="refused",
        )
    if found.items:
        raise FlowRefused(found.items)
    draft.stamp(state.document, today)
    checked = check(draft.as_json())
    if checked.refused or checked.document is None:
        raise FlowRefused(checked.refused)
    after = FlowState(checked.document, draft.kept_view())
    return Applied(after, checked, diff(after, state))


class _Draft:
    """The document as plain data while edits run. The result is checked as
    a whole at the end, so the edits may pass through a broken middle."""

    def __init__(self, state: FlowState) -> None:
        self.doc = copy.deepcopy(state.document.as_json())
        self.view: FlowView = dict(state.view)

    @property
    def blocks(self) -> list[dict[str, Any]]:
        return self.doc["blocks"]

    def as_json(self) -> dict[str, Any]:
        return self.doc

    def kept_view(self) -> FlowView:
        ids = {b["id"] for b in self.blocks}
        return {i: v for i, v in self.view.items() if i in ids}

    def find(self, block_id: str, found: Problems) -> dict[str, Any] | None:
        block = next((b for b in self.blocks if b["id"] == block_id), None)
        if block is None:
            found.add(
                "missing_block",
                block_id,
                "id",
                Words(f"There is no block “{block_id}”.", f"Δεν υπάρχει μπλοκ «{block_id}»."),
                Words(
                    "Open the strategy again to see its blocks.",
                    "Ανοίξτε ξανά τη στρατηγική για να δείτε τα μπλοκ της.",
                ),
                weight="refused",
            )
        return block

    def apply(self, edit: FlowEdit, found: Problems) -> None:
        match edit:
            case AddBlock():
                self._add(edit)
            case RemoveBlock():
                if self.find(edit.id, found) is not None:
                    self._remove(edit.id)
            case SetFields():
                if (block := self.find(edit.id, found)) is not None:
                    _set_fields(block, edit.set)
            case SetTry():
                if (block := self.find(edit.id, found)) is not None:
                    span = None if edit.low is None else [edit.low, edit.high]
                    _merge(block, "try", {edit.field: span})
            case Connect():
                if (block := self.find(edit.to, found)) is not None:
                    _merge(block, "in", {edit.input: edit.source})
            case Disconnect():
                if (block := self.find(edit.to, found)) is not None:
                    _merge(block, "in", {edit.input: None})
            case SetOff():
                if (block := self.find(edit.id, found)) is not None:
                    block.pop("off", None)
                    if edit.off:
                        block["off"] = True
            case UpgradeBlock():
                if (block := self.find(edit.id, found)) is not None:
                    self._upgrade(block)
            case SetText():
                for name, value in edit.model_dump(exclude={"op"}, exclude_none=True).items():
                    self.doc[name] = value
            case SetInterval():
                self.doc["decides"] = {"interval": edit.interval}
            case SetView():
                if self.find(edit.id, found) is not None:
                    if edit.view is None:
                        self.view.pop(edit.id, None)
                    else:
                        self.view[edit.id] = edit.view

    def _add(self, edit: AddBlock) -> None:
        new = edit.block
        taken = {b["id"] for b in self.blocks}
        known = get_block(new.kind, new.v)
        block: dict[str, Any] = {
            "id": new.id or free_id(new.kind.rsplit(".", 1)[-1][:32], taken),
            "kind": new.kind,
            "v": new.v or (known.version if known is not None else 1),
        }
        _merge(block, "set", new.set)
        _merge(block, "in", new.inputs)
        _merge(block, "try", new.tries)
        if new.off:
            block["off"] = True
        at = len(self.blocks) if edit.at is None else edit.at
        self.blocks.insert(at, block)

    def _upgrade(self, block: dict[str, Any]) -> None:
        newest = get_block(block["kind"])
        if newest is None or newest.version == block["v"]:
            return
        settings = newest.settings_from(block.get("set", {}), block["v"])
        block["v"] = newest.version
        block["set"] = {}
        _merge(block, "set", settings)

    def _remove(self, block_id: str) -> None:
        self.doc["blocks"] = [b for b in self.blocks if b["id"] != block_id]
        self.view.pop(block_id, None)
        for block in self.blocks:
            gone = {k: None for k, source in block.get("in", {}).items() if source == block_id}
            _merge(block, "in", gone)

    def stamp(self, before: FlowDocument, today: str) -> None:
        """Write the settings only the server writes."""
        for block in self.blocks:
            known = get_block(block["kind"], block["v"])
            if known is None or not known.stamped:
                continue
            old = before.block(block["id"])
            same_kind = old is not None and old.kind == block["kind"]
            stamps = known.stamp(
                block.get("set", {}), old.set if old is not None and same_kind else None, today
            )
            _merge(block, "set", dict.fromkeys(known.stamped) | stamps)


def _set_fields(block: dict[str, Any], values: dict[str, Any]) -> None:
    """New settings, and the ranges to try that still belong to them."""
    before = block.get("set", {})
    _merge(block, "set", values)
    known = get_block(block["kind"])
    if (ranges := block.pop("try", None)) and known is not None:
        _merge(block, "try", moved(ranges, known, before, block.get("set", {})))


def _merge(block: dict[str, Any], part: str, values: dict[str, Any]) -> None:
    """Put ``values`` into a part of a block. ``None`` takes one out, and an
    empty part goes away, so a document has one way to say one thing."""
    merged = {k: v for k, v in (block.get(part, {}) | values).items() if v is not None}
    if merged:
        block[part] = merged
    else:
        block.pop(part, None)


def diff(before: FlowState, after: FlowState) -> list[dict[str, Any]]:
    """The edits that turn ``before`` into ``after``."""
    edits: list[dict[str, Any]] = []
    a, b = before.document.as_json(), after.document.as_json()
    old = {x["id"]: x for x in a["blocks"]}
    new = {x["id"]: x for x in b["blocks"]}
    same = {i for i in old if i in new and _kind(old[i]) == _kind(new[i])}
    edits += [{"op": "remove_block", "id": i} for i in old if i not in same]
    edits += [
        {"op": "add_block", "block": x, "at": at}
        for at, x in enumerate(b["blocks"])
        if x["id"] not in same
    ]
    for i in (i for i in new if i in same):
        known = get_block(new[i]["kind"], new[i]["v"])
        stamped = known.stamped if known is not None else frozenset()
        changed = {k: v for k, v in _changes(old[i], new[i], "set").items() if k not in stamped}
        if changed:
            edits.append({"op": "set_fields", "id": i, "set": changed})
        # A change of settings moves the ranges by itself, so start from there.
        after_set = copy.deepcopy(old[i])
        _set_fields(after_set, changed)
        for name, span in _changes(after_set, new[i], "try").items():
            low, high = span or (None, None)
            edits.append({"op": "set_try", "id": i, "field": name, "low": low, "high": high})
        # A connection to a removed block went with it.
        kept = {k: s for k, s in old[i].get("in", {}).items() if s in same}
        for name, source in _changes({"in": kept}, new[i], "in").items():
            edits.append(
                {"op": "disconnect", "to": i, "input": name}
                if source is None
                else {"op": "connect", "to": i, "input": name, "from": source}
            )
        if old[i].get("off", False) != new[i].get("off", False):
            edits.append({"op": "set_off", "id": i, "off": new[i].get("off", False)})
    text = {k: b.get(k, "") for k in ("name", "description", "hypothesis") if a.get(k) != b.get(k)}
    if text:
        edits.append({"op": "set_text", **text})
    if a["decides"] != b["decides"]:
        edits.append({"op": "set_interval", "interval": b["decides"]["interval"]})
    for i in new:
        was = before.view.get(i) if i in same else None
        now = after.view.get(i)
        if was != now:
            shown = now.model_dump(exclude_defaults=True) if now is not None else None
            edits.append({"op": "set_view", "id": i, "view": shown})
    return edits


def _kind(block: dict[str, Any]) -> tuple[str, int]:
    return (block["kind"], block["v"])


def _changes(old: dict[str, Any], new: dict[str, Any], part: str) -> dict[str, Any]:
    a, b = old.get(part, {}), new.get(part, {})
    return {k: b.get(k) for k in [*a, *(k for k in b if k not in a)] if a.get(k) != b.get(k)}
