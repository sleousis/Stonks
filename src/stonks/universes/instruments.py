"""Join the lake on the permanent instrument id (REQ-DATA-UNI-7).

``instrument_ids`` (lake migration 031, ``store/instrument_ids.py``) names
the instrument behind each ticker *of today*. Data written with a ticker of
its own day, such as a fund's holdings list of 2021, first needs the key
that holds the company's history now. :class:`InstrumentIndex` finds it the
same way the membership refresh does (``universes/member_keys.py``), then
reads the id.

- Bars, profiles and stored membership rows already use today's keys, so
  they join on the ticker directly.
- Fund holdings join on the ticker and the day of the list.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK
from stonks.core.interval import Interval
from stonks.store.instrument_ids import KeyChange
from stonks.universes.member_keys import (
    BundledSymbolChanges,
    LakeMemberKeyResolver,
    SymbolChangeSource,
    stored_symbol_changes,
)

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake


def apply_symbol_changes(
    lake: DuckDBLake, *, changes: SymbolChangeSource | None = None, today: date | None = None
) -> int:
    """Move ids along every due ticker change, the bundled ones and those in
    the lake. Safe to repeat. Returns how many ids moved."""
    source = changes or BundledSymbolChanges()
    return lake.apply_instrument_changes(
        [
            KeyChange(c.old, c.new, c.effective, c.valid_from)
            for c in [*source.changes(), *stored_symbol_changes(lake)]
        ],
        today=today,
    )


class InstrumentIndex:
    """Reads of one lake keyed on the permanent instrument id."""

    def __init__(
        self,
        lake: DuckDBLake,
        *,
        as_of: date | None = None,
        changes: SymbolChangeSource | None = None,
    ) -> None:
        self._lake = lake
        self._as_of = as_of or SYSTEM_CLOCK.now().date()
        self._resolver = LakeMemberKeyResolver(changes)

    def ids_at(self, pairs: Sequence[tuple[str, date]]) -> list[str | None]:
        """The id of the instrument each ``(ticker, day)`` named on that
        day, ``None`` when the lake does not know it."""
        unique = list(dict.fromkeys(pairs))
        keys = self._resolver.keys_at(self._lake, unique, self._as_of)
        ids = self._lake.instrument_ids(keys)
        by_pair = {pair: ids.get(key) for pair, key in zip(unique, keys, strict=True)}
        return [by_pair[p] for p in pairs]

    def bars(
        self,
        instrument_id: str,
        interval: Interval = Interval.DAY_1,
        *,
        start: date | datetime = date(1900, 1, 1),
        end: date | datetime = date(2200, 1, 1),
    ) -> pd.DataFrame:
        """The bars of one instrument, with its ``instrument_id``."""
        ticker = self._lake.tickers_by_instrument_id([instrument_id]).get(instrument_id, "")
        frame = self._lake.get_bars(ticker, interval, start, end)
        return frame.assign(instrument_id=instrument_id)

    def membership(self, universe_id: str) -> pd.DataFrame:
        """The universe's stored spans with each member's ``instrument_id``."""
        frame = self._lake.get_universe_membership(universe_id)
        tickers = [str(t) for t in frame["ticker"]]
        ids = self._lake.instrument_ids(tickers)
        return _with_ids(frame, [ids.get(t) for t in tickers])

    def fund_holdings(self, funds: Any, *, as_of: date | None = None) -> pd.DataFrame:
        """``DuckDBLake.fund_holdings`` with the ``instrument_id`` each
        holding's ticker named on the day of the list."""
        frame = self._lake.fund_holdings(funds, as_of=as_of or self._as_of)
        pairs = [
            (str(h), cast(date, pd.Timestamp(d).date()))
            for h, d in zip(frame["holding"], frame["as_of"], strict=True)
        ]
        return _with_ids(frame, self.ids_at(pairs))


def _with_ids(frame: pd.DataFrame, ids: Iterable[str | None]) -> pd.DataFrame:
    return frame.assign(instrument_id=pd.Series(list(ids), index=frame.index, dtype=object))
