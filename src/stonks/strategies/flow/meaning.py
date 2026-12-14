"""What a strategy does, as one short code (REQ-FLOW-DOC-4).

Two documents with the same meaning trade the same way. The code covers the
blocks that reach Holdings with their versions, settings and connections, and
how often the strategy decides. It leaves out the name, the texts, the layout,
the order of the blocks and the ids a person gave them. So a retyped strategy
gets the code of the first one, and a block that changes nothing does not
change it.

The count of checks follows this code, never a compiled spec.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from stonks.strategies.flow.document import FlowDocument
from stonks.strategies.flow.registry import get_block
from stonks.strategies.flow.rules_v1 import open_rules


def meaning_of(document: FlowDocument) -> str:
    """The code of a document that :func:`~stonks.strategies.flow.checking.check`
    did not refuse (it has no loop and every connection ends somewhere)."""
    blocks = {b.id: b for b in document.blocks}
    made: dict[str, str] = {}

    def code(block_id: str) -> str:
        if block_id in made:
            return made[block_id]
        b = blocks[block_id]
        inputs = {name: code(source) for name, source in b.inputs.items()}
        block = get_block(b.kind)
        if block is None:
            part: Any = {"set": b.set, "in": inputs}
            kind = b.kind
        else:
            part = block.meaning(_with_defaults(block, b.set), inputs)
            kind = block.same_as or block.kind
        made[block_id] = _digest([kind, b.v, part])
        return made[block_id]

    ends = [b.id for b in document.blocks if b.kind == "targets"] or list(blocks)
    return _digest([document.decides.interval, sorted(code(i) for i in ends)])


def meaning_of_rules(spec: Any) -> str:
    """The same code for a version 1 rule spec."""
    return meaning_of(open_rules(spec).document)


def _with_defaults(block: Any, settings: dict[str, Any]) -> dict[str, Any]:
    try:
        return block.Settings.model_validate(settings).model_dump(mode="json", by_alias=True)
    except ValueError:
        return settings


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:32]
