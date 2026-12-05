"""The indices a picker can offer: what each index source can fetch.

An :class:`IndexOffer` is one index one source can fetch, with its display
name. Sources list them through ``index_ids`` and ``index_names`` on the
:class:`~stonks.universes.index_sources.base.IndexSource` seam, so a new
source is one new module and this file does not change.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from stonks.universes.registry import index_source_classes


@dataclass(frozen=True)
class IndexOffer:
    index_id: str
    name: str
    source_id: str
    priority: int


def index_offers(sources: Mapping[str, type] | None = None) -> list[IndexOffer]:
    """Every ``(index, source)`` pair the sources can fetch, by index id and
    then by source priority (the source to try first comes first)."""
    classes = index_source_classes() if sources is None else sources
    offers: list[IndexOffer] = []
    for source_id, cls in classes.items():
        names: Mapping[str, str] = getattr(cls, "index_names", {}) or {}
        ids = dict.fromkeys([*getattr(cls, "index_ids", ()), *names])
        priority = int(getattr(cls, "priority", 100))
        offers.extend(
            IndexOffer(
                index_id=i,
                name=names.get(i) or default_name(i),
                source_id=source_id,
                priority=priority,
            )
            for i in ids
        )
    offers.sort(key=lambda o: (o.index_id, o.priority, o.source_id))
    return offers


def default_name(index_id: str) -> str:
    """A readable name for an index no source names (``ftse_mib`` is
    ``FTSE MIB``)."""
    return index_id.replace("_", " ").upper()
