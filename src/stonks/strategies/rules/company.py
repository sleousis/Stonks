"""The whole-series form of the company figures (REQ-FLOW-LIVE-13).

A backtest reads a company figure one decision at a time: a point-in-time
view of the lake (:mod:`stonks.store.pit`) gives the reports known then, and
:class:`~stonks.strategies._fundamentals.FundamentalsReader` works the
figure out. Between two reports nothing but the price moves, so this module
works the reports' part (:class:`~stonks.strategies._fundamentals.CompanyFacts`)
out once for each stretch of days on which it cannot change, with the same
reader, and puts the price of every bar in.

:class:`CompanyReports` holds what the lake knows of one company, every
version of every report with the time Stonks first saw it, and its figures
as filed with the SEC, which a decision reads before the vendor's
(:mod:`stonks.store.statement_sources`, REQ-LEAD-HIST-12). It is plain data:
the app reads it and the preview worker gets it with the bars.

``tests/unit/test_company_series.py`` proves every value equal, bit for bit,
to the one the backtest reads through its views.
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, Any

import numpy as np
import pandas as pd
from pandas import util as pd_util

from stonks.core.corporate_actions import Split
from stonks.core.interval import Interval, decision_reach, known_through
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.store.filed_series import CADENCES, FiledStatement, read_filed
from stonks.store.lake import STATEMENT_COLUMNS
from stonks.store.pit import SHARE_COUNT_LAG_DAYS
from stonks.store.statement_sources import in_other_currency
from stonks.store.statement_versions import KNOWN_AT, STATEMENT_KEY
from stonks.strategies._fundamentals import (
    DEFAULT_FILING_LAG_DAYS,
    DEFAULT_MAX_AGE_DAYS,
    STATEMENT_ITEMS,
    CompanyFacts,
    FundamentalsReader,
    _finite,
    _History,
)

if TYPE_CHECKING:
    from stonks.strategies.rules.series import NameBars, Pair

_AVAILABLE = "available_date"
_ONE_DAY = timedelta(days=1)
_US = "datetime64[us]"
#: The figures that divide by the market cap, so they move with the price.
_PRICED = frozenset({"earnings_yield", "fcf_yield"})


@dataclass(frozen=True)
class CompanyReports:
    """Every report, share count and split of one company in the lake, with
    only what the figures read: it travels to the worker with each preview."""

    ticker: str
    #: statement -> every version of its rows, oldest period first and per
    #: period oldest version first, with ``known_at`` and ``available_date``
    statements: Mapping[str, pd.DataFrame] = field(default_factory=dict)
    #: ``(day the count describes, shares)``, oldest first
    shares: tuple[tuple[date, float | None], ...] = ()
    #: oldest first
    splits: tuple[Split, ...] = ()
    #: statement -> every version of its figures as filed with the SEC
    filed: Mapping[str, FiledStatement] = field(default_factory=dict)

    @classmethod
    def read(cls, lake: Any, ticker: str) -> CompanyReports:
        """From the lake itself, not from a view: each value is cut to its
        own decision when it is worked out."""
        statements = {}
        versions: Any = getattr(lake, "get_statement_versions", None)
        history: Any = getattr(lake, "get_statement_history", None)
        filed = read_filed(lake, ticker, STATEMENT_COLUMNS) if versions is not None else {}
        # a company that reports in another currency keeps the vendor's values
        extra = ("currency",) if filed else ()
        for table, items in STATEMENT_ITEMS.items():
            if versions is not None:
                frame = versions(
                    table,
                    ticker,
                    missing_filing_lag_days=DEFAULT_FILING_LAG_DAYS,
                    columns=(*items, *extra),
                )
            elif history is not None:  # a lake that keeps no versions
                frame = history(table, ticker, missing_filing_lag_days=DEFAULT_FILING_LAG_DAYS)
            else:
                continue
            # a company only the SEC knows still has its statements
            if frame is not None and (len(frame) or filed):
                kept = {*STATEMENT_KEY, KNOWN_AT, _AVAILABLE, *items, *extra}
                frame = frame[[c for c in frame.columns if c in kept]]
                statements[table] = frame.reset_index(drop=True)
        counts: tuple[tuple[date, float | None], ...] = ()
        read: Any = getattr(lake, "get_shares_outstanding", None)
        if read is not None:
            frame = read(ticker)
            counts = tuple(
                (_day(d), _finite(s)) for d, s in zip(frame["date"], frame["shares"], strict=True)
            )
        events = LakeCorporateActions(lake).load([ticker]).for_ticker(ticker)
        splits = tuple(e for e in events if isinstance(e, Split))
        reports = cls(ticker, statements, counts, splits, filed)
        _ = reports.fingerprint  # worked out once, it travels along
        return reports

    @property
    def empty(self) -> bool:
        return not self.statements

    def published_by(self, day: date) -> date | None:
        """The day the newest report out by ``day`` came out."""
        out = [
            np.asarray(pd.to_datetime(f[_AVAILABLE]), dtype="datetime64[D]")
            for f in self.statements.values()
            if _AVAILABLE in f.columns and len(f)
        ]
        known = [s[s <= np.datetime64(day, "D")] for s in out]
        newest = [s.max() for s in known if len(s)]
        return max(newest).item() if newest else None

    def loaded_later(self, day: date) -> bool:
        """Whether Stonks first loaded the newest report of ``day`` after it,
        so its figures may hold corrections nobody knew then (P12). A
        statement as filed with the SEC keeps its own time and never does."""
        at = np.datetime64(day, "D")
        for table, frame in self.statements.items():
            if table in self.filed or not {KNOWN_AT, _AVAILABLE} <= set(frame.columns):
                continue
            out = np.asarray(pd.to_datetime(frame[_AVAILABLE]), dtype="datetime64[D]")
            seen = np.asarray(pd.to_datetime(frame[KNOWN_AT]), dtype="datetime64[D]")
            there = out <= at
            if there.any() and seen[there & (out == out[there].max())].min() > at:
                return True
        return False

    @cached_property
    def fingerprint(self) -> str:
        """A name for this content, for a memo of what was worked out from it."""
        row_hashes: Any = pd_util.hash_pandas_object
        digest = hashlib.blake2b(digest_size=16)
        for table in sorted(self.statements):
            frame = self.statements[table]
            digest.update(f"{table}:{','.join(map(str, frame.columns))}".encode())
            digest.update(row_hashes(frame.astype(str), index=False).to_numpy())
        for table in sorted(self.filed):
            digest.update(f"{table}:{','.join(self.filed[table].items)}".encode())
            for values in self.filed[table].arrays():
                digest.update(values.tobytes())
        digest.update(repr((self.shares, self.splits)).encode())
        return digest.hexdigest()


class _Table:
    """One statement's versions, ready to pick those known at a decision
    exactly as :func:`stonks.store.statement_versions.known_versions` does."""

    def __init__(self, frame: pd.DataFrame, filed: FiledStatement | None = None) -> None:
        self.frame = frame.drop(columns=[KNOWN_AT], errors="ignore")
        self.filed = filed
        n = len(frame)
        self.available = _stamps(frame[_AVAILABLE])
        self.known = _stamps(frame[KNOWN_AT]) if KNOWN_AT in frame else None
        keys = [c for c in STATEMENT_KEY if c in frame.columns]
        group = frame.groupby(keys, sort=False).ngroup().to_numpy()
        self.group = group
        self.period_end = [_day(d) for d in frame["period_end"]]
        if self.known is None or n == 0:
            self.first = np.ones(n, dtype=bool)
            self.order = np.arange(n)
            return
        earliest = np.full(int(group.max()) + 1, np.datetime64("9999-12-31", "us"))
        np.fmin.at(earliest, group, self.known)
        self.first = self.known == earliest[group]
        #: by the time seen, rows seen together in the order they came
        self.order = np.argsort(self.known, kind="stable")

    def picked(self, reach: np.datetime64, filed_by: np.datetime64) -> np.ndarray:
        """The rows a decision may read, in their input order."""
        if not len(self.frame):
            return np.array([], dtype=int)
        may = self.available <= filed_by
        if self.known is not None:
            may &= self.first | (self.known <= reach)
        rows = self.order[may[self.order]]
        latest = np.full(int(self.group.max()) + 1, -1)
        latest[self.group[rows]] = rows  # the last one written is the latest seen
        return np.sort(latest[latest >= 0])

    def history(self, rows: np.ndarray, filed: np.ndarray | None) -> _History:
        """The ``rows`` picked, under the SEC's figures of the mask ``filed``
        as a view lays them (:mod:`stonks.store.statement_sources`)."""
        if self.filed is None or filed is None or self._foreign[rows].any():
            return _History(self.frame.iloc[rows])
        items = {name: values[rows] for name, values in self._items.items()}
        merged = self.filed.merge(
            filed, self._ends[rows], self._cadence[rows], self.available[rows], items
        )
        return _History.of_arrays(
            merged.available, merged.period_end, merged.frequency, merged.columns
        )

    @cached_property
    def _foreign(self) -> np.ndarray:
        return in_other_currency(pd.Series(self.frame["currency"])).to_numpy(dtype=bool)

    @cached_property
    def _ends(self) -> np.ndarray:
        return np.array(self.period_end, dtype="datetime64[D]")

    @cached_property
    def _cadence(self) -> np.ndarray:
        return np.array([CADENCES.index(str(f)) for f in self.frame["frequency"]], dtype=np.int64)

    @cached_property
    def _items(self) -> dict[str, np.ndarray]:
        dates = {*STATEMENT_KEY, _AVAILABLE, "currency"}
        return {
            str(c): pd.Series(pd.to_numeric(self.frame[c], errors="coerce")).to_numpy(dtype=float)
            for c in self.frame.columns
            if c not in dates
        }


def _day(value: Any) -> date:
    stamp: Any = pd.Timestamp(value)
    return stamp.date()


def _stamps(column: Any) -> np.ndarray:
    return pd.to_datetime(pd.Series(column), errors="coerce").to_numpy(dtype=_US)


@dataclass(frozen=True, eq=False)
class _Decision:
    """What a point-in-time view lets a decision see (:mod:`stonks.store.pit`)."""

    reach: np.datetime64
    filed_by: np.datetime64
    known: date

    @classmethod
    def at(cls, as_of: datetime, interval: Interval | None) -> _Decision:
        return cls(
            reach=np.datetime64(decision_reach(as_of, interval), "us"),
            filed_by=np.datetime64(as_of.date(), "us"),
            known=known_through(as_of, interval),
        )


class _Reader(FundamentalsReader):
    """The reader of the backtest over :class:`CompanyReports`. Only where
    the rows come from differs: a statement known unchanged at two decisions
    is one object, so its sums are worked out once."""

    def __init__(self, reports: CompanyReports) -> None:
        super().__init__()
        self._reports = reports
        self.tables = {
            name: _Table(frame, reports.filed.get(name))
            for name, frame in reports.statements.items()
        }
        self._picks: dict[tuple[str, bytes, bytes], _History] = {}
        self._none = _History(pd.DataFrame())

    def history(self, lake: _Decision, table: str, ticker: str) -> _History:
        found = self.tables.get(table)
        if found is None:
            return self._none
        rows = found.picked(lake.reach, lake.filed_by)
        filed = found.filed.seen(lake.reach, lake.filed_by) if found.filed is not None else None
        key = (table, rows.tobytes(), b"" if filed is None else filed.tobytes())
        if key not in self._picks:
            self._picks[key] = found.history(rows, filed)
        return self._picks[key]

    def _splits(self, lake: _Decision, ticker: str) -> list[Split]:
        return [s for s in self._reports.splits if s.ex_date <= lake.known]

    def _history_shares(self, lake: _Decision, ticker: str) -> list[tuple[date, float | None]]:
        last = lake.known - timedelta(days=SHARE_COUNT_LAG_DAYS)
        return [(d, s) for d, s in self._reports.shares if d <= last]


class CompanyFigures:
    """The figures of one company at every bar of a strategy that decides on
    ``interval`` bars."""

    def __init__(self, reports: CompanyReports, interval: Interval | None = None) -> None:
        self.reports = reports
        self.interval = interval
        #: what the reports say, by the stretch the bar read and the decision
        #: stand in: shared by every figure of a strategy
        self._facts: dict[tuple[int, int], CompanyFacts | None] = {}

    # Worked out at the first bar asked for: a preview whose values are all
    # kept already never needs them.

    @cached_property
    def _reader(self) -> _Reader:
        return _Reader(self.reports)

    @cached_property
    def _turns(self) -> np.ndarray:
        """Every moment from which a decision may read something else. One
        too many costs a little time. One missing would be a wrong value, so
        a rule that compares a day lists the day it turns true, for a
        decision at the close (``- length``) and by the calendar day."""
        # the reach of a decision is its bar's start plus a constant
        somewhere = datetime(2024, 1, 2, 12)
        length = decision_reach(somewhere, self.interval) - somewhere
        lengths = {length, _ONE_DAY} if self.interval is None else {length}
        turns: list[datetime] = []

        def day(value: date, *more: int) -> None:
            at = datetime(value.year, value.month, value.day)
            for days in (0, *more):
                start = at + timedelta(days=days)
                turns.extend((start, start + _ONE_DAY))
                turns.extend(start + _ONE_DAY - x for x in lengths)

        age = DEFAULT_MAX_AGE_DAYS + 1
        for table in self._reader.tables.values():
            for stamp in table.available[~np.isnat(table.available)]:
                day(_day(stamp))
            for end in set(table.period_end):
                day(end, age)
            if table.known is not None:
                seen = np.unique(table.known[~table.first & ~np.isnat(table.known)])
                turns.extend(s.item() - x for s in seen for x in lengths)
        for filed in self.reports.filed.values():
            known = np.concatenate([filed.known, filed.year_known])
            by_day = np.concatenate([filed.by_day, filed.year_by_day])
            for stamp in np.unique(known[by_day]):
                day(_day(stamp))
            turns.extend(s.item() - x for s in np.unique(known[~by_day]) for x in lengths)
            for sent in np.unique(filed.filed):
                day(sent.item(), 1)  # a period only the filing has counts from the next day
            for end in np.unique(filed.period_end):
                day(end.item(), age)
        for counted, _ in self.reports.shares:
            day(counted, SHARE_COUNT_LAG_DAYS, DEFAULT_FILING_LAG_DAYS, age)
        for split in self.reports.splits:
            day(split.ex_date)
        return np.unique(np.array(turns, dtype=_US))

    def pair(self, kind: str, bars: NameBars, start: int, stop: int) -> Pair:
        """The ``(previous, current)`` figure at the bars ``start`` to
        ``stop``: the current one as known at the bar, the previous one as
        known on the bar before, in the shares of the bar decided on."""
        from stonks.strategies.rules.series import Pair

        count = max(0, stop - start)
        current, previous = np.full(count, np.nan), np.full(count, np.nan)
        if count == 0 or self.reports.empty:
            return Pair(previous, current)
        first = max(0, start - 1)
        stamps = bars.timestamps[first:stop]
        # A midnight bar reads as a day and any other as mid-session, so the
        # two never share a stretch.
        midnight = stamps == stamps.astype("datetime64[D]")
        stretch = (2 * np.searchsorted(self._turns, stamps, side="right") + midnight).tolist()
        closes = bars.windows("close", 2, start, stop)
        for k in range(count):
            i = start + k - first
            here = stretch[i]
            current[k] = _value(kind, self._at((here, here), stamps[i], stamps[i]), closes[k, 1])
            if i:
                known = self._at((stretch[i - 1], here), stamps[i - 1], stamps[i])
                previous[k] = _value(kind, known, closes[k, 0])
        return Pair(previous, current)

    def _at(
        self, key: tuple[int, int], read: np.datetime64, decided: np.datetime64
    ) -> CompanyFacts | None:
        """What the reports say of the bar ``read`` at the decision on ``decided``."""
        if key not in self._facts:
            when: Any = decided.item()
            self._facts[key] = self._reader.facts(
                self.reports.ticker,
                read.item(),
                _Decision.at(when, self.interval),
                priced_on=when.date(),
            )
        return self._facts[key]


def _value(kind: str, facts: CompanyFacts | None, price: float) -> float:
    if facts is None:
        return np.nan
    found = facts.at_price(float(price))[kind] if kind in _PRICED else getattr(facts, kind)
    return np.nan if found is None else found
