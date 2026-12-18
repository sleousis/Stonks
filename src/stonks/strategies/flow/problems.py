"""What the server says about a document that is not right (REQ-FLOW-DOC-5).

A problem names the blocks, the field, one plain sentence and one fix. Three
weights: ``refused`` cannot be saved at all, ``unfinished`` can be saved but
not tested, ``warning`` stops nothing.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Literal

from stonks.strategies.flow.words import Words

Weight = Literal["refused", "unfinished", "warning"]


@dataclass(frozen=True)
class Fix:
    """What to do about it. ``edits`` does it in one tap when the server can
    (the same typed edits every editor sends), and is empty otherwise."""

    text: Words
    edits: tuple[dict[str, Any], ...] = ()


@dataclass(frozen=True)
class Problem:
    code: str
    blocks: tuple[str, ...]
    field: str
    message: Words
    fix: Fix
    weight: Weight = "unfinished"

    @property
    def path(self) -> str:
        return ".".join(p for p in (self.blocks[0] if self.blocks else "", self.field) if p)

    def lighter(self) -> Problem:
        return replace(self, weight="warning") if self.weight == "unfinished" else self


@dataclass
class Problems:
    items: list[Problem] = field(default_factory=list)

    def add(
        self,
        code: str,
        blocks: str | tuple[str, ...],
        field: str,
        message: Words,
        fix: Words,
        *,
        edits: tuple[dict[str, Any], ...] = (),
        weight: Weight = "unfinished",
    ) -> None:
        ids = (blocks,) if isinstance(blocks, str) else blocks
        self.items.append(Problem(code, ids, field, message, Fix(fix, edits), weight))


class FlowRefused(ValueError):
    """A document or an edit the server does not take. Nothing was changed."""

    def __init__(self, problems: list[Problem]) -> None:
        self.problems = problems
        super().__init__(" ".join(p.message.en for p in problems))
