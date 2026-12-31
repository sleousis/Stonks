"""The strategy document: blocks, and what each one reads (REQ-FLOW-DOC-1).

Pure data. A connection is stored at the block that receives it (``in``), so
there is no second list that could disagree. The layout lives beside the
document in a *view* and never in it, so moving a box changes nothing.

This module only knows the shape. :mod:`stonks.strategies.flow.checking` decides
whether a document makes sense.
"""

from __future__ import annotations

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

FORMAT = "stonks.flow"
VERSION = 1

#: REQ-FLOW-LIMIT-1. ``MAX_NESTING`` is far above the 16 levels a condition
#: may have: it only keeps a hostile document from being walked at all.
MAX_BLOCKS = 100
MAX_CONNECTIONS = 250
MAX_BYTES = 512 * 1024
MAX_NESTING = 64

NAME_CHARS = 100
DESCRIPTION_CHARS = 2000
HYPOTHESIS_CHARS = 4000

ID_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]{0,31}$"

#: The same pattern as an indicator id in a version 1 rule spec, because a
#: Measure block's id becomes one.
BlockId = Annotated[str, StringConstraints(pattern=ID_PATTERN)]
BlockKind = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_.]{0,63}$")]

#: A setting, or a condition by its path in the block's rows.
TryName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z_]{0,31}(\[\d{1,2}\]){0,16}$")]
#: The lowest and the highest value to try.
Span = Annotated[
    list[Annotated[float, Field(allow_inf_nan=False)]], Field(min_length=2, max_length=2)
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class FlowBlock(_Strict):
    """One block: what it is, its settings, and which blocks feed it."""

    id: BlockId
    kind: BlockKind
    v: int = Field(default=1, ge=1, description="Version of the block's maths.")
    set: dict[str, Any] = Field(
        default_factory=dict, description="Settings. One that is left out has its default."
    )
    inputs: dict[BlockId, BlockId] = Field(
        default_factory=dict,
        alias="in",
        description="What it reads: the name of the input and the id of the block that feeds it.",
    )
    tries: dict[TryName, Span] = Field(
        default_factory=dict,
        alias="try",
        description="Values the lab may try: the lowest and the highest, by the name of the "
        "setting or the place of the condition (`all[0]`).",
    )
    off: bool = Field(
        default=False,
        description="Switched off: the strategy runs as if the block were not there. It keeps "
        "its settings and connections (REQ-FLOW-WIRE-6).",
    )


class Decides(_Strict):
    interval: str = Field(default="1d", max_length=8)


class FlowDocument(_Strict):
    """A strategy as blocks."""

    format: Literal["stonks.flow"] = FORMAT
    version: Literal[1] = VERSION
    name: str = Field(default="", max_length=NAME_CHARS)
    description: str = Field(default="", max_length=DESCRIPTION_CHARS)
    hypothesis: str = Field(
        default="", max_length=HYPOTHESIS_CHARS, description="Why it should work (P1)."
    )
    decides: Decides = Field(default_factory=Decides)
    blocks: list[FlowBlock] = Field(default_factory=list)

    def block(self, block_id: str) -> FlowBlock | None:
        return next((b for b in self.blocks if b.id == block_id), None)

    def switched_on(self) -> FlowDocument:
        """The document without the blocks that are switched off, and without
        the connections to them: what a test and the trading run see."""
        off = {b.id for b in self.blocks if b.off}
        if not off:
            return self
        kept = [
            b.model_copy(update={"inputs": {k: s for k, s in b.inputs.items() if s not in off}})
            for b in self.blocks
            if not b.off
        ]
        return self.model_copy(update={"blocks": kept})

    def as_json(self) -> dict[str, Any]:
        """The stored form: ``in`` under its own name, empty parts left out."""
        out = self.model_dump(mode="json", by_alias=True, exclude={"blocks"})
        for text in ("description", "hypothesis"):
            if not out[text]:
                del out[text]
        out["blocks"] = [
            {
                k: v
                for k, v in b.model_dump(mode="json", by_alias=True).items()
                if v or k not in ("set", "in", "try", "off")
            }
            for b in self.blocks
        ]
        return out


class BlockView(_Strict):
    """Where a block sits on the map and how it looks there."""

    x: float | None = Field(default=None, allow_inf_nan=False)
    y: float | None = Field(default=None, allow_inf_nan=False)
    colour: str | None = Field(default=None, pattern=r"^[a-z]{1,16}$")
    collapsed: bool = False


#: Block id to its place on the map. Saved beside the document.
FlowView = dict[str, BlockView]


def free_id(wanted: str, taken: set[str]) -> str:
    """``wanted``, or ``wanted_2``, ``wanted_3``, ... when it is taken."""
    candidate, n = wanted, 1
    while candidate in taken:
        n += 1
        suffix = f"_{n}"
        candidate = wanted[: 32 - len(suffix)] + suffix
    return candidate
