"""The index-source seam: fetch an index's constituents and change history.

An :class:`IndexSource` returns a vendor-agnostic
:class:`~stonks.universes.base.IndexHistory` with canonical tickers
(``AAPL.US``); the vendor's page or API shape stays inside the adapter.
Adapters are discovered from this package by ``source_id``.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from typing import ClassVar

from stonks.universes.base import IndexHistory


class IndexSourceError(RuntimeError):
    """The adapter could not fetch or parse the history."""


class IndexSource(ABC):
    source_id: ClassVar[str]
    #: Index codes this source serves (e.g. ``("sp500",)``). Empty when
    #: the source serves any code its vendor lists.
    index_ids: ClassVar[tuple[str, ...]]
    #: Display names of the indices to offer in pickers. A source whose
    #: ``index_ids`` is empty offers only these.
    index_names: ClassVar[Mapping[str, str]] = {}
    #: Lower first: the source tried first when several serve one index.
    priority: ClassVar[int] = 100
    #: The data source (``stonks.ingest.sources``) this adapter reads
    #: through, built from the app's settings; ``None`` when it needs none.
    data_source_id: ClassVar[str | None] = None

    @abstractmethod
    def fetch(self, index_id: str) -> IndexHistory:
        """The current constituents plus the change history of ``index_id``."""
