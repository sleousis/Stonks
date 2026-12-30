"""What a strategy does, as one short code (REQ-FLOW-DOC-4).

Two documents with the same meaning trade the same way. The code covers the
blocks that reach Holdings with their versions, settings and connections, and
how often the strategy decides. It leaves out the name, the texts, the layout,
the order of the blocks and the ids a person gave them. So a retyped strategy
gets the code of the first one, and a block that changes nothing does not
change it.

This is the code of a document, finished or not. How often a strategy was
checked is counted on the rules it runs as, which keeps old and new drafts in
one count.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from stonks.strategies.flow.document import FlowDocument
from stonks.strategies.flow.ranges import ranges_meaning
from stonks.strategies.flow.registry import get_block


def meaning_of(document: FlowDocument) -> str:
    """The code of a document that :func:`~stonks.strategies.flow.checking.check`
    did not refuse (it has no loop and every connection ends somewhere)."""
    document = document.switched_on()  # a block that is off means nothing
    blocks = {b.id: b for b in document.blocks}
    made: dict[str, str] = {}

    def code(block_id: str) -> str:
        if block_id in made:
            return made[block_id]
        b = blocks[block_id]
        inputs = {name: code(source) for name, source in b.inputs.items() if source in blocks}
        block = get_block(b.kind, b.v)
        if block is None:
            part: Any = {"set": b.set, "in": inputs}
            kind = b.kind
        else:
            part = block.meaning(_with_defaults(block, b.set), inputs)
            kind = block.same_as or block.kind
        whole = [kind, b.v, part]
        if b.tries:  # left out when there are none, so older codes stay
            whole.append(sorted(ranges_meaning(b, inputs)))
        made[block_id] = _digest(whole)
        return made[block_id]

    ends = [b.id for b in document.blocks if b.kind == "targets"] or list(blocks)
    return _digest([document.decides.interval, sorted(code(i) for i in ends)])


def _with_defaults(block: Any, settings: dict[str, Any]) -> dict[str, Any]:
    try:
        return block.Settings.model_validate(settings).model_dump(mode="json", by_alias=True)
    except ValueError:
        return settings


def _digest(value: Any) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(text.encode("ascii")).hexdigest()[:32]
