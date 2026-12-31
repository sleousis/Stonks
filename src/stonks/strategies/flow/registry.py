"""Every block there is, found in :mod:`stonks.strategies.flow.blocks`.

Adding a block is one new module there. Nothing else is edited: the
catalogue, the document schema, the checks, the API and the MCP tools all
read this registry (REQ-FLOW-BLOCK-1).
"""

from __future__ import annotations

import unicodedata
from functools import cache

import stonks.strategies.flow.blocks as _blocks
from stonks.core.discovery import discover_instances
from stonks.strategies.flow.base import Block


@cache
def block_registry() -> dict[str, Block]:
    """``kind -> block``, in the order of the Add list."""
    found = discover_instances(
        _blocks, Block, "kind", what="block kind", accept=lambda cls: not cls.superseded
    )
    return dict(sorted(found.items(), key=lambda kv: (kv[1].question.place, kv[1].place, kv[0])))


@cache
def _versions(newest: type[Block]) -> tuple[Block, ...]:
    return tuple(cls() for cls in (newest, *newest.earlier))


def block_versions(kind: str) -> tuple[Block, ...]:
    """Every version of a kind Stonks can still run, newest first."""
    newest = block_registry().get(kind)
    return () if newest is None else _versions(type(newest))


def get_block(kind: str, version: int | None = None) -> Block | None:
    """The block of a kind: the newest, or the ``version`` asked for."""
    if version is None:
        return block_registry().get(kind)
    return next((b for b in block_versions(kind) if b.version == version), None)


def plain_text(text: str) -> str:
    """Lower case without accents, so "μεσος" finds "Μέσος"."""
    split = unicodedata.normalize("NFD", text.casefold())
    return "".join(c for c in split if not unicodedata.combining(c)).replace("ς", "σ")


def search_blocks(text: str) -> list[Block]:
    """The blocks of the Add list whose plain name, trade name, question or
    sentence holds every word of ``text``, in English or Greek
    (REQ-FLOW-BLOCK-17). Matches in a name come first."""
    words = plain_text(text).split()
    offered = [b for b in block_registry().values() if b.offered]
    if not words:
        return offered

    def rank(block: Block) -> int | None:
        names = plain_text(" ".join((*block.name.texts(), *block.trade_name.texts())))
        rest = plain_text(" ".join((*block.sentence.texts(), *block.question.words.texts())))
        if all(w in names for w in words):
            return 0
        return 1 if all(w in f"{names} {rest}" for w in words) else None

    ranked = [(r, i, b) for i, b in enumerate(offered) if (r := rank(b)) is not None]
    return [b for _, _, b in sorted(ranked, key=lambda x: x[:2])]
