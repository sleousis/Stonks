"""The few blocks to offer at an open connection (REQ-FLOW-WIRE-4).

A block is offered when it gives what the connection takes and works the
moment it is added. The input names the likeliest ones, the rest follow in
the order of the Add list. No central list: a new block is offered where its
type fits.
"""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from stonks.strategies.flow.base import Block, Input
from stonks.strategies.flow.document import FlowBlock
from stonks.strategies.flow.registry import block_registry

#: Choices at one open connection.
MOST = 6


def works_at_once(block: Block) -> bool:
    """Its starting settings need nothing from a person. A rule is filled in
    from the number it is connected to, so it counts."""
    if block.named_inputs is not None:
        return True
    start: dict[str, Any] = dict(block.start)
    try:
        block.Settings.model_validate(start)
    except ValidationError:
        return False
    return next(iter(block.problems(start, {})), None) is None


def suggested(into: Input, of: str | None = None) -> list[str]:
    """At most :data:`MOST` kinds that fit ``into``, most likely first. The kind
    ``of`` that is asking is left out: a block is no help to itself."""
    asking = block_registry().get(of) if of else None

    def suits(b: Block) -> bool:
        """The block that asks has nothing against it, as a pair has against
        a list that is not two stocks."""
        if asking is None or into.name == "~":
            return True
        source = {into.name: FlowBlock(id="new", kind=b.kind, v=b.version, set=dict(b.start))}
        return next(iter(asking.problems_behind(dict(asking.start), source)), None) is None

    fits = [
        b.kind
        for b in block_registry().values()
        if b.kind != of and b.offered and into.takes in b.outputs and works_at_once(b) and suits(b)
    ]
    likely = [k for k in into.likely if k in fits]
    return [*likely, *(k for k in fits if k not in likely)][:MOST]
