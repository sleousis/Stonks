"""The SEC's figures laid over one company's statements, for many decisions.

:mod:`stonks.store.statement_sources` merges the figures a company filed
with the SEC into the vendor's statements for one decision
(REQ-LEAD-HIST-12). It works on frames, for any number of names, and takes
tens of milliseconds. The whole-series form of the company figures
(:mod:`stonks.strategies.rules.company`) needs that merge for every stretch
of days between two reports, some 60 times a name, while a person waits
(REQ-FLOW-SPEED-2).

:class:`FiledStatement` holds one statement's filed figures as arrays, with
all that does not depend on the decision worked out once: which figure,
period and cadence a row speaks of, which row wins a cell, and when it
became known. :meth:`FiledStatement.merge` then picks and places them for
one decision with the rules of ``statement_sources``, whose module text says
why each one is there. The constants come from there.

``tests/unit/test_company_series.py`` proves the result equal, bit for bit,
to what a point-in-time view reads, at every bar.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from stonks.store.filed_facts import FIGURE_KEY
from stonks.store.filed_quarters import with_worked_out_quarters
from stonks.store.statement_sources import (
    _ANNUAL_FORMS,
    _FLOW_DAYS,
    _INSTANT_TABLE,
    _UNITS,
    FIRST_FILED,
    OUTFLOWS,
    PERIOD_REACH_DAYS,
    _concept_rank,
    sec_line_items,
    us_listed,
)

__all__ = ["CADENCES", "FiledStatement", "MergedStatement", "read_filed"]

_DAY = "datetime64[D]"
_US = "datetime64[us]"
#: The frequency each cadence stands for, in the order a statement lists them.
CADENCES = ("A", "Q")


@dataclass(frozen=True, eq=False)
class MergedStatement:
    """One statement as a decision reads it, oldest period first."""

    period_end: np.ndarray
    #: 0 a year, 1 a quarter, as in :data:`CADENCES`
    cadence: np.ndarray
    #: the first day a decision uses the row
    available: np.ndarray
    columns: Mapping[str, np.ndarray]

    @property
    def frequency(self) -> np.ndarray:
        return np.array(CADENCES, dtype=object)[self.cadence]


@dataclass(frozen=True, eq=False)
class FiledStatement:
    """The filed figures of one company that belong in one statement, oldest
    known first."""

    #: the line items ``item`` counts in
    items: tuple[str, ...]
    #: when a row became known, and whether that is the day after its filing
    #: date, for a filing with no acceptance time
    known: np.ndarray
    by_day: np.ndarray
    #: the figure a row is a version of, and whether its first version counts
    figure: np.ndarray
    first: np.ndarray
    item: np.ndarray
    #: 0 a year, 1 a quarter, 2 a balance, which counts for both
    cadence: np.ndarray
    period_end: np.ndarray
    filed: np.ndarray
    value: np.ndarray
    #: of two rows for one cell the lower one wins
    order: np.ndarray
    #: the period ends of annual reports, with when each became known
    year_end: np.ndarray
    year_known: np.ndarray
    year_by_day: np.ndarray

    @classmethod
    def of(cls, facts: pd.DataFrame, table: str, columns: Sequence[str]) -> FiledStatement:
        """From every version of a company's filed figures
        (:meth:`~stonks.store.lake.DuckDBLake.get_filed_facts`), and of the
        quarters worked out from them, for the statement ``table`` with
        ``columns``."""
        by_day = (facts["known_at_basis"] == "filing_date").to_numpy(dtype=bool)
        accepted = _stamps(facts["known_at"], _US)
        next_day = _stamps(facts["filing_date"], _DAY) + 1
        known = np.where(by_day, next_day.astype(_US), accepted)
        ends = _stamps(facts["period_end"], _DAY)
        yearly = facts["form"].str.upper().str.startswith(_ANNUAL_FORMS).to_numpy(dtype=bool)
        years = pd.DataFrame({"end": ends, "known": known, "by_day": by_day}).loc[yearly]
        years = years.drop_duplicates()

        items = tuple(sec_line_items(columns))
        starts = _stamps(facts["period_start"], _DAY)
        instant = np.isnat(starts)
        days = (ends - starts).astype(float) + 1  # nan for a balance
        cadence = np.full(len(facts), -1, dtype=np.int8)
        if table == _INSTANT_TABLE:
            cadence[instant] = 2
        else:
            for code, frequency in enumerate(CADENCES):
                low, high = _FLOW_DAYS[frequency]
                cadence[(days >= low) & (days <= high)] = code
        mine = facts["line_item"].isin(items) & facts["unit"].isin(_UNITS) & (cadence >= 0)
        # as the versions are chosen: by the time known, then by filing
        ordered = facts.loc[mine.to_numpy()].sort_values(
            ["known_at", "accession_number"], kind="stable"
        )
        at = ordered.index.to_numpy()
        ranks = _concept_rank()
        rank = np.array([ranks.get(str(c), 99) for c in ordered["concept"]], dtype=np.int64)
        filed = _stamps(ordered["filing_date"], _DAY)
        start = np.where(instant[at], np.iinfo(np.int64).max, starts[at].astype(np.int64))
        order = np.empty(len(at), dtype=np.int64)
        order[np.lexsort((start, filed, rank))] = np.arange(len(at))
        value = ordered["value"].to_numpy(dtype=float)
        paid = ordered["line_item"].isin(sorted(OUTFLOWS)).to_numpy(dtype=bool)
        places = {name: i for i, name in enumerate(items)}
        return cls(
            items=items,
            known=known[at],
            by_day=by_day[at],
            figure=ordered.groupby(list(FIGURE_KEY), sort=False, dropna=False)
            .ngroup()
            .to_numpy(dtype=np.int64),
            first=ordered["line_item"].isin(sorted(FIRST_FILED)).to_numpy(dtype=bool),
            item=np.array([places[str(i)] for i in ordered["line_item"]], dtype=np.int64),
            cadence=cadence[at],
            period_end=ends[at],
            filed=filed,
            value=np.where(paid, -value, value),
            order=order,
            year_end=years["end"].to_numpy(dtype=_DAY),
            year_known=years["known"].to_numpy(dtype=_US),
            year_by_day=years["by_day"].to_numpy(dtype=bool),
        )

    def arrays(self) -> list[np.ndarray]:
        """Every array, for a fingerprint of the content."""
        return [v for v in vars(self).values() if isinstance(v, np.ndarray)]

    def seen(self, reach: np.datetime64, filed_by: np.datetime64) -> np.ndarray:
        """The rows a decision reads, as a mask over the figures and then the
        annual reports: what was accepted by ``reach`` and, for a filing
        known by its day only, what counts by the day ``filed_by``."""
        known = np.concatenate([self.known, self.year_known])
        by_day = np.concatenate([self.by_day, self.year_by_day])
        return np.where(by_day, known <= filed_by, known <= reach)

    def merge(
        self,
        seen: np.ndarray,
        period_end: np.ndarray,
        cadence: np.ndarray,
        available: np.ndarray,
        columns: Mapping[str, np.ndarray],
    ) -> MergedStatement:
        """The vendor's rows (oldest period first, one a period and
        ``cadence``, 0 a year and 1 a quarter, in dollars) with the figures
        of the rows ``seen`` in place, and the periods only the SEC has."""
        cells = self._cells(seen)
        if not len(cells.row):
            return MergedStatement(period_end, cadence, available, columns)
        ends = self._row_periods(cells, period_end, cadence)
        off = np.abs(cells.period_end - ends).astype(np.int64)
        # one figure a cell: the closest period end, then the earlier one
        best = np.lexsort((cells.period_end.astype(np.int64), off))
        keys = _keys(ends, cells.cadence) * len(self.items) + self.item[cells.row]
        _, firsts = np.unique(keys[best], return_index=True)
        chosen = best[firsts]
        row, ends, of = cells.row[chosen], ends[chosen], cells.cadence[chosen]

        stored = _keys(period_end, cadence)
        wanted = _keys(ends, of)
        every = np.union1d(stored, wanted)
        spot = np.searchsorted(every, stored)
        out_available = np.full(len(every), np.iinfo(np.int64).max)
        np.minimum.at(
            out_available, np.searchsorted(every, wanted), self.filed[row].astype(np.int64) + 1
        )
        out_available[spot] = available.astype(_DAY).astype(np.int64)
        merged: dict[str, np.ndarray] = {}
        for name, values in columns.items():
            full = np.full(len(every), np.nan)
            full[spot] = values
            if name in self.items:
                here = self.item[row] == self.items.index(name)
                value = self.value[row[here]]
                target = np.searchsorted(every, wanted[here])
                full[target] = np.where(np.isnan(value), full[target], value)
            merged[name] = full
        return MergedStatement(
            period_end=(every // 2).astype(_DAY),
            cadence=every % 2,
            available=out_available.astype(_DAY),
            columns=merged,
        )

    def _cells(self, seen: np.ndarray) -> _Cells:
        """The winning row of each (period, cadence, line item), before the
        periods are matched to the vendor's."""
        count = len(self.figure)
        rows = np.flatnonzero(seen[:count])
        if not len(rows):
            nothing = np.array([], dtype=np.int64)
            return _Cells(nothing, nothing.astype(_DAY), nothing)
        # one version a figure: the last one known, or the first one filed
        version = np.full(int(self.figure.max()) + 1, -1)
        version[self.figure[rows]] = rows
        early = rows[self.first[rows]][::-1]
        version[self.figure[early]] = early
        picked = version[version >= 0]
        # a quarter that can no longer be worked out has no value
        picked = picked[~np.isnan(self.value[picked])]
        years = self.year_end[seen[count:]]
        cadence = self.cadence[picked]
        annual = picked[(cadence != 1) & np.isin(self.period_end[picked], years)]
        quarter = picked[cadence != 0]
        row = np.concatenate([annual, quarter])
        of = np.repeat([0, 1], [len(annual), len(quarter)])
        first = np.argsort(self.order[row], kind="stable")
        row, of = row[first], of[first]
        keys = _keys(self.period_end[row], of) * len(self.items) + self.item[row]
        _, winners = np.unique(keys, return_index=True)
        return _Cells(row[winners], self.period_end[row[winners]], of[winners])

    @staticmethod
    def _row_periods(cells: _Cells, period_end: np.ndarray, cadence: np.ndarray) -> np.ndarray:
        """The period end of the row each figure goes in: the vendor's
        nearest within :data:`PERIOD_REACH_DAYS`, else the last of the SEC's
        own that lie that close together."""
        out = cells.period_end.copy()
        for code in (0, 1):
            mine = np.flatnonzero(cells.cadence == code)
            ends = np.unique(cells.period_end[mine]).astype(np.int64)
            if not len(ends):
                continue
            to = ends.copy()
            matched = np.zeros(len(ends), dtype=bool)
            held = period_end[cadence == code].astype(_DAY).astype(np.int64)
            if len(held):
                after = np.searchsorted(held, ends, side="left")
                before = np.searchsorted(held, ends, side="right") - 1
                far = np.iinfo(np.int64).max
                back = np.where(before >= 0, ends - held[np.maximum(before, 0)], far)
                last = len(held) - 1
                ahead = np.where(after <= last, held[np.minimum(after, last)] - ends, far)
                nearest = np.where(back <= ahead, np.maximum(before, 0), np.minimum(after, last))
                matched = np.minimum(back, ahead) <= PERIOD_REACH_DAYS
                to[matched] = held[nearest[matched]]
            alone = np.flatnonzero(~matched)
            if len(alone):
                group = np.cumsum(np.diff(ends[alone], prepend=ends[alone][0]) > PERIOD_REACH_DAYS)
                last_of = np.searchsorted(group, group, side="right") - 1
                to[alone] = ends[alone][last_of]
            place = np.searchsorted(ends, cells.period_end[mine].astype(np.int64))
            out[mine] = to[place].astype(_DAY)
        return out


@dataclass(frozen=True, eq=False)
class _Cells:
    """Figures by the row of :class:`FiledStatement` they come from."""

    row: np.ndarray
    period_end: np.ndarray
    cadence: np.ndarray


def _keys(ends: np.ndarray, cadence: np.ndarray) -> np.ndarray:
    """One number a (period, cadence), in the order a statement lists them."""
    return ends.astype(_DAY).astype(np.int64) * 2 + cadence


def _stamps(column: Any, unit: str) -> np.ndarray:
    return pd.to_datetime(pd.Series(column), errors="coerce").to_numpy(dtype=_US).astype(unit)


def read_filed(
    lake: Any, ticker: str, tables: Mapping[str, Sequence[str]]
) -> dict[str, FiledStatement]:
    """The filed figures of ``ticker`` a point-in-time view of ``lake`` lays
    over each statement of ``tables`` (name -> its columns), empty when it
    would read none: a name listed elsewhere, or none stored."""
    read: Any = getattr(lake, "get_filed_facts", None)
    if not us_listed(ticker) or not callable(read):
        return {}
    try:
        stored = not lake.sql("SELECT 1 FROM filed_fact_versions LIMIT 1").empty
    except Exception:  # an old lake without the table, as the view treats it
        return {}
    facts: Any = read([ticker]) if stored else None
    if facts is None or facts.empty:
        return {}
    facts = with_worked_out_quarters(facts.reset_index(drop=True))
    return {table: FiledStatement.of(facts, table, columns) for table, columns in tables.items()}
