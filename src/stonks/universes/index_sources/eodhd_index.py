"""Index members and their history from the configured EODHD source.

EODHD serves, for each index it lists under ``INDX``, the members today
and every past member with its start and end dates (delisted names too),
so a stored index universe rebuilds membership on any past day without
survivorship bias. The vendor's payload is parsed in the ingest adapter
(``stonks.ingest.sources.eodhd_reference``); this module only turns the
vendor-neutral rows into an :class:`IndexHistory`.

Index ids are canonical (``sp500`` for ``GSPC``); any other id is the
vendor code in lower case (``ftse`` for ``FTSE``). The backfill's
``index_constituents`` phase stores the same histories, so a universe with
``source = "stored"`` reads them without a call.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from typing import ClassVar

import requests

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.clock import today as utc_today
from stonks.ingest.sources.base import DataSource, DataSourceError
from stonks.universes.base import IndexChange, IndexHistory
from stonks.universes.index_sources.base import IndexSource, IndexSourceError


def _default_source() -> DataSource:
    from stonks.config import load_settings
    from stonks.ingest.sources.registry import build_eodhd

    return build_eodhd(load_settings().sources)


def _utc_day() -> date:
    return utc_today(SYSTEM_CLOCK)


class EodhdIndexSource(IndexSource):
    source_id = "eodhd"
    #: Every index EODHD lists; ids are checked by the vendor.
    index_ids: ClassVar[tuple[str, ...]] = ()
    #: The indices pickers offer before any history is stored.
    index_names: ClassVar[Mapping[str, str]] = {
        "sp500": "S&P 500",
        "nasdaq100": "Nasdaq 100",
        "dow_jones_industrial": "Dow Jones Industrial Average",
        "russell2000": "Russell 2000",
        "ftse": "FTSE 100",
        "gdaxi": "DAX 40",
        "fchi": "CAC 40",
        "stoxx50e": "Euro Stoxx 50",
        "n225": "Nikkei 225",
        "hsi": "Hang Seng",
    }
    #: Full histories with past members, so it comes first.
    priority: ClassVar[int] = 10
    data_source_id: ClassVar[str | None] = "eodhd"

    def __init__(
        self,
        source: DataSource | None = None,
        today: Callable[[], date] = _utc_day,
    ) -> None:
        self._source = source
        self._today = today

    def fetch(self, index_id: str) -> IndexHistory:
        from stonks.ingest.sources.eodhd_reference import vendor_index_code

        try:
            source = self._source or _default_source()
            row = source.fetch_index_components(vendor_index_code(index_id), self._today())
        except (DataSourceError, requests.RequestException, ValueError) as exc:
            raise IndexSourceError(f"could not fetch index {index_id!r} from EODHD: {exc}") from exc
        if not row.members and not row.changes:
            raise IndexSourceError(f"EODHD lists no members for index {index_id!r}")
        return IndexHistory(
            index_id=index_id,
            as_of=row.as_of if row.members else None,
            constituents=row.members,
            changes=tuple(IndexChange(c.ticker, c.change_date, c.action) for c in row.changes),
            source=self.source_id,
        )
