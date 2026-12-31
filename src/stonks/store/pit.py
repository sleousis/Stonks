"""A point-in-time view of the lake (BL-49, principle P12).

``PointInTimeLake(lake, as_of)`` is a read-only proxy over a
:class:`~stonks.store.lake.DuckDBLake` that clamps every read to what was
known at a decision on the bar starting at ``as_of``. The backtest engine
and the tick hand it to strategies instead of the lake, so a strategy
cannot read the future even by mistake (a wrong ``as_of``, a missing
filter, a whole-history read).

What "known" means (``stonks.core.interval``, one rule for the whole
system): the decision is made at the close of its bar, ``as_of + L`` (the
*reach*, ``L`` = ``decision_interval``; without one a midnight ``as_of`` is
a daily decision). Then:

- **bars** are visible when complete: a bar of interval ``I`` stamped
  ``S`` when ``S + I <= reach`` (:meth:`PointInTimeLake.bar_cutoff`);
- **day-stamped rows** are known once their day has ended
  (:attr:`PointInTimeLake.known_through`): statements by
  ``available_date`` (the day after the filing date, since a filing may
  land after the close: usable from the decision bar's start day, daily
  or intraday) and, per period, the version Stonks had seen by the
  decision (a restatement seen later stays hidden, DuckDB 018), macro prints by their period end plus the publication
  lag: the series' default (``store/macro_lags.py``: monthly 15 days,
  quarterly 30, annual 90, a daily close such as the VIX none) or a
  longer one the caller passes (REQ-DATA-PIT-6),
  share counts :data:`SHARE_COUNT_LAG_DAYS` after the period date they
  carry, dividends, splits, bond yields and TVL by their day;
- **filings** (roadmap 23.13) by their acceptance time ``known_at``: a
  filing accepted after the decision's close is hidden. An insider trade
  with no acceptance time counts from the day after its filing date, and
  an amended one replaces the first report from the amendment's acceptance;
- **analyst estimates** by when Stonks stored each version: never filed,
  so nothing before the first stored version (REQ-LEAD-HIST-5);
- **earnings reports** by the latest moment their timing allows on the
  report day (:mod:`stonks.calendars.known`): a daily decision sees every
  report of its day, an intraday one only those out by its close. The
  calendar itself (dates and estimates of reports still to come) reads as
  known at the decision's close (``get_earnings_calendar_as_known``,
  DuckDB 038);

- **universe membership** shows spans that started by then, and an exit
  dated later reads as still open (nobody knew it yet);
- **names** (``bar_tickers``) are listed once their first bar is visible;
- static profile reads (asset classes, sectors) pass through. Sector
  versions show those seen by the reach, plus each name's first version;
- raw ``sql()`` raises :class:`PointInTimeViolation` unless the view was
  built with ``allow_raw=True``, and nothing else of the lake (writes, the
  connection) is reachable. A reader the lake itself lacks is missing on
  the view too, so ``getattr(lake, name, None)`` checks keep working.

Views of one run share a :class:`PitSession`, which reads each full
history (bars of a series, a statement table, a macro series) from the
lake once and slices it per view in memory. A run makes one session and
one cheap view per decision: ``session.at(as_of)``.

A session says which names its views list (``listed``), because a strategy
that ranks ranks what ``bar_tickers`` returns. Every session made in ``src/``
passes it: the run's names (``lab.dataset.listed_tickers``), or
:data:`WHOLE_LAKE` where nothing is ranked. One view may list more than its
session: the tickers its strategy declares
(``strategies._common.strategy_view``).
"""

from __future__ import annotations

from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from stonks.calendars.known import known_moments
from stonks.core.interval import Interval, decision_reach, known_through, visible_cutoff
from stonks.core.timeutil import as_datetime
from stonks.core.timing import timed
from stonks.store.holdings_reports import standing_lines
from stonks.store.insider_lines import REPLACED_BY, standing
from stonks.store.statement_versions import (
    GRADE,
    KNOWN_AT,
    MACRO_KEY,
    estimates_known_by,
    known_versions,
)

__all__ = ["WHOLE_LAKE", "PitSession", "PointInTimeLake", "PointInTimeViolation"]

#: ``PitSession(lake, listed=WHOLE_LAKE)``: list every name in the lake. A
#: strategy that ranks then ranks and reads all of them (P49).
WHOLE_LAKE: None = None

# Bounds wide enough to cover every bar a lake can hold.
#: Days a share count stays hidden after the period date it carries: a
#: quarterly count is published with the 10-Q, up to about 45 days later.
SHARE_COUNT_LAG_DAYS = 45
#: Days a holder's row stays hidden after the period end it carries: a
#: manager's quarterly report is due 45 days after the quarter, a fund's
#: holdings are public 60 days after it.
HOLDER_LAG_DAYS: Mapping[str, int] = {"institution": 45, "fund": 60}
_HISTORY_START = datetime(1900, 1, 1)
_HISTORY_END = datetime(2200, 1, 1)


class PointInTimeViolation(PermissionError):
    """A read through a point-in-time view could see the future."""


def _day(value: Any) -> date:
    """The calendar day of a date, datetime or timestamp."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return as_datetime(pd.Timestamp(value).to_pydatetime()).date()


def _names(listed: Iterable[str] | None) -> tuple[str, ...] | None:
    return None if listed is None else tuple(dict.fromkeys(str(t) for t in listed))


def _on_or_before(column: pd.Series, day: date) -> pd.Series:
    """Rows whose day stamp in ``column`` is known by ``day`` (NULLs are not)."""
    stamps = pd.to_datetime(column, errors="coerce")
    return (stamps.notna() & (stamps <= pd.Timestamp(day))).astype(bool)


def _stamps(frame: pd.DataFrame, column: str) -> np.ndarray:
    """``column`` as numpy timestamps, NaT where there is none."""
    if frame.empty:  # a lake without the table gives a frame without columns
        return np.empty(0, dtype="datetime64[us]")
    return pd.to_datetime(pd.Series(frame[column]), errors="coerce").to_numpy("datetime64[us]")


def _rows(frame: pd.DataFrame | None, mask: pd.Series) -> pd.DataFrame:
    if frame is None:
        return pd.DataFrame()
    return pd.DataFrame(frame.loc[mask.to_numpy()]).reset_index(drop=True)


@dataclass(frozen=True)
class _KnownFacts:
    """One company's SEC figures and which of them a decision may read."""

    full: pd.DataFrame
    mask: np.ndarray

    def known(self) -> pd.DataFrame:
        return pd.DataFrame(self.full.loc[self.mask]).reset_index(drop=True)


def _fact_stamps(full: pd.DataFrame) -> tuple[pd.DataFrame, np.ndarray, np.ndarray]:
    """``full`` (filed statement figures) with when each row became known
    and whether that is a day after the filing date, for a filing with no
    acceptance time (REQ-LEAD-HIST-9)."""
    if full.empty:
        return full, np.array([], dtype="datetime64[us]"), np.array([], dtype=bool)
    by_day = (full["known_at_basis"] == "filing_date").to_numpy(dtype=bool)
    accepted = pd.to_datetime(full["known_at"]).to_numpy(dtype="datetime64[us]")
    next_day = pd.to_datetime(full["filing_date"]) + pd.Timedelta(days=1)
    stamps = np.where(by_day, next_day.to_numpy(dtype="datetime64[us]"), accepted)
    return full, stamps, by_day


class PitSession:
    """The full-history reads of one lake, shared by the views of one run.

    ``cached(key, load)`` loads once per key. Rows written to the lake after
    a key was first read are not seen, so scope a session to one run (one
    backtest, one tick).

    ``listed`` scopes the names the session's views list (``bar_tickers``)
    to those tickers: a run, in the lab and in production alike, lists only
    its data tickers, the same names a worker snapshot holds (RS-01), and
    never reads the whole bar store (P49). :data:`WHOLE_LAKE`, the default,
    lists every name in the lake: code in ``src/`` always says which."""

    def __init__(
        self,
        lake: Any,
        *,
        listed: Iterable[str] | None = WHOLE_LAKE,
        traded: Iterable[str] | None = None,
    ) -> None:
        """``traded``: the names the run may trade, without the benchmark and
        the tickers a strategy only reads. ``None``: not known."""
        self.lake = lake
        self.listed: tuple[str, ...] | None = _names(listed)
        self.traded: tuple[str, ...] | None = _names(traded)
        self._cache: dict[Hashable, Any] = {}
        self._latest: dict[Hashable, tuple[Hashable, Any]] = {}

    def at(
        self,
        as_of: Any,
        *,
        decision_interval: Interval | None = None,
        allow_raw: bool = False,
        listed: Iterable[str] | None = None,
        traded: Iterable[str] | None = None,
    ) -> PointInTimeLake:
        """The view of this session's lake at a decision on ``as_of``.
        ``listed`` names what this view lists instead of the session's, and
        ``traded`` what its strategy may trade."""
        return PointInTimeLake(
            self.lake,
            as_of,
            decision_interval=decision_interval,
            allow_raw=allow_raw,
            session=self,
            listed=listed,
            traded=traded,
        )

    def cached(self, key: Hashable, load: Callable[[], Any]) -> Any:
        if key not in self._cache:
            with timed("reading"):
                self._cache[key] = load()
        return self._cache[key]

    def latest(self, slot: Hashable, state: Hashable, build: Callable[[], Any]) -> Any:
        """The value of ``slot`` built for ``state``, rebuilt only when the
        state changes. One value is kept per slot, so a run that walks
        through years of decisions does not pile them up."""
        held = self._latest.get(slot)
        if held is not None and held[0] == state:
            return held[1]
        value = build()
        self._latest[slot] = (state, value)
        return value

    def __deepcopy__(self, memo: dict[int, Any]) -> PitSession:
        return self  # shared state, like the lake it reads


#: Reader name -> the lake method it needs (the view lacks it when the lake does).
_READERS: Mapping[str, str] = {
    "get_bars": "get_bars",
    "get_prices": "get_prices",
    "stream_coverage": "stream_coverage",
    "get_statement_history": "get_statement_history",
    "get_statements_as_of": "get_statements_as_of",
    "get_income_statement": "get_income_statement",
    "get_balance_sheet": "get_balance_sheet",
    "get_cash_flow_statement": "get_cash_flow_statement",
    "get_macro_series": "get_macro_series",
    "get_shares_outstanding": "get_shares_outstanding",
    "get_dividends": "get_dividends",
    "get_corporate_actions": "get_corporate_actions",
    "get_bond_yields": "get_bond_yields",
    "get_defi_tvl": "get_defi_tvl",
    "get_insider_transactions": "get_insider_transaction_versions",
    "get_corporate_filings": "get_corporate_filings",
    "get_institutional_holdings": "get_institutional_holding_versions",
    "get_filed_facts": "get_filed_facts",
    "get_european_facts": "get_european_facts",
    "statement_sources": "get_statement_versions",
    "statement_with_sources": "get_statement_versions",
    "get_earnings_calendar": "get_earnings_calendar",
    "get_earnings_calendar_as_known": "get_earnings_calendar_as_of",
    "get_analyst_forecasts": "get_analyst_forecast_versions",
    "get_analyst_ratings": "get_analyst_ratings",
    "get_institutional_holders": "get_institutional_holders",
    "members_as_of": "members_between",
    "members_between": "members_between",
    "get_universe_membership": "get_universe_membership",
    "universe_ids": "universe_ids",
    "get_asset_classes": "get_asset_classes",
    "instrument_sectors": "instrument_sectors",
    "instrument_sector_versions": "instrument_sector_versions",
    "bar_tickers": "bar_first_stamps",
    "sql": "sql",
}


class PointInTimeLake:
    """A read-only view of ``lake`` at a decision on ``as_of`` (module doc)."""

    def __init__(
        self,
        lake: Any,
        as_of: Any,
        *,
        decision_interval: Interval | None = None,
        allow_raw: bool = False,
        session: PitSession | None = None,
        listed: Iterable[str] | None = None,
        traded: Iterable[str] | None = None,
    ) -> None:
        self._lake = lake
        self._as_of = as_datetime(as_of)
        self._decision = decision_interval
        self._allow_raw = allow_raw
        self._session = session if session is not None else PitSession(lake, listed=listed)
        self._listed = self._session.listed if listed is None else _names(listed)
        self._traded = self._session.traded if traded is None else _names(traded)
        self._reach = decision_reach(self._as_of, decision_interval)
        self._known = known_through(self._as_of, decision_interval)
        #: Filings carry no time of day, so one is used from the day after
        #: it (``available_date``): by the decision bar's start day, daily or
        #: intraday (BE-22).
        self._filed_by = self._as_of.date()

    # ---- the decision ---------------------------------------------------------

    @property
    def as_of(self) -> datetime:
        """The start of the decision bar."""
        return self._as_of

    @property
    def decision_interval(self) -> Interval | None:
        return self._decision

    @property
    def reach(self) -> datetime:
        """The close of the decision bar: nothing after it is known."""
        return self._reach

    @property
    def known_through(self) -> date:
        """The last day whose day-stamped rows are known."""
        return self._known

    @property
    def pit_session(self) -> PitSession:
        """The session this view reads through (shared by one run's views)."""
        return self._session

    @property
    def listed(self) -> tuple[str, ...] | None:
        """The names ``bar_tickers`` may list, ``None`` for the whole lake."""
        return self._listed

    @property
    def traded(self) -> tuple[str, ...] | None:
        """The names the run may trade (what a score compares), or ``None``
        when the run did not say."""
        return self._traded

    def bar_cutoff(self, interval: Interval) -> datetime:
        """The latest visible stamp of an ``interval`` bar."""
        return visible_cutoff(self._as_of, interval, self._decision)

    def bar_cutoffs(self) -> Callable[[Interval], datetime]:
        """:meth:`bar_cutoff` as a function that holds no reference to this
        view, so a cache stored under the view as a weak key never pins it
        (the 2026-12-08 memory incident)."""
        as_of, decision = self._as_of, self._decision
        return lambda interval: visible_cutoff(as_of, interval, decision)

    def __repr__(self) -> str:
        return f"PointInTimeLake(as_of={self._as_of.isoformat()})"

    def __deepcopy__(self, memo: dict[int, Any]) -> PointInTimeLake:
        return self  # a view, like the lake it wraps, is shared, never copied

    # ---- dispatch ---------------------------------------------------------------

    def __getattr__(self, name: str) -> Any:
        needs = _READERS.get(name)
        if needs is None:
            raise AttributeError(f"{name!r} is not a point-in-time read of the lake")
        if not callable(getattr(self._lake, needs, None)):
            raise AttributeError(f"the lake has no {needs!r}")
        return getattr(self, f"_read_{name}")

    def _cached(self, key: Hashable, load: Callable[[], Any]) -> Any:
        return self._session.cached(key, load)

    def _clamp_day(self, value: Any) -> date:
        return self._known if value is None else min(_day(value), self._known)

    # ---- bars ------------------------------------------------------------------

    def _read_get_bars(self, ticker: str, interval: Interval, start: Any, end: Any) -> pd.DataFrame:
        full = self._cached(
            ("bars", ticker, interval.code),
            lambda: self._lake.get_bars(ticker, interval, _HISTORY_START, _HISTORY_END),
        )
        if full is None or full.empty:
            return pd.DataFrame(columns=getattr(full, "columns", None))
        stamps = pd.to_datetime(full["timestamp"])
        hi = self.bar_cutoff(interval)
        if end is not None:
            hi = min(hi, as_datetime(end))
        mask = stamps <= pd.Timestamp(hi)
        if start is not None:
            mask &= stamps >= pd.Timestamp(as_datetime(start))
        return _rows(full, mask)

    def _read_stream_coverage(
        self, ticker: str, interval: Interval, start: Any, end: Any
    ) -> dict[datetime, str]:
        """What the streamed bars of a series cover, up to the last bar this
        view may read."""
        last = min(self.bar_cutoff(interval), as_datetime(end))
        return self._lake.stream_coverage(ticker, interval, start, last)

    @timed("reading")
    def _read_get_prices(self, ticker: str, start: Any, end: Any) -> pd.DataFrame:
        last = self.bar_cutoff(Interval.DAY_1).date()
        return self._lake.get_prices(ticker, start, last if end is None else min(_day(end), last))

    def _read_bar_tickers(self, interval: Interval) -> list[str]:
        listed = self._listed
        if listed is None:
            first = self._cached(
                ("bar_first_stamps", interval.code), lambda: self._lake.bar_first_stamps(interval)
            )
        else:
            first = self._cached(
                ("bar_first_stamps", interval.code, listed),
                lambda: self._lake.bar_first_stamps(interval, tickers=listed),
            )
        cutoff = self.bar_cutoff(interval)
        return sorted(t for t, ts in first.items() if ts <= cutoff)

    # ---- statements --------------------------------------------------------------

    def _versioned(self) -> bool:
        """The lake keeps statement versions (DuckDB 018)."""
        return callable(getattr(self._lake, "get_statement_versions", None))

    def _versions(self, statement: str, ticker: str, lag: int, python_dates: bool) -> pd.DataFrame:
        return self._cached(
            ("statement_versions", statement, ticker, lag, python_dates),
            lambda: self._lake.get_statement_versions(
                statement, ticker, missing_filing_lag_days=lag, python_dates=python_dates
            ),
        )

    def _read_get_statement_history(
        self, statement: str, ticker: str, *, missing_filing_lag_days: int = 90
    ) -> pd.DataFrame:
        """Per period, the version known at the decision (P12): filed by
        then, and seen by then unless it is the first version."""
        if self._versioned():
            full = self._versions(statement, ticker, missing_filing_lag_days, True)
            available, seen_at = self._cached(
                ("history_stamps", statement, ticker, missing_filing_lag_days),
                lambda: (_stamps(full, "available_date"), _stamps(full, KNOWN_AT)),
            )
            filed = available <= np.datetime64(self._filed_by)
            facts = self._sec_facts(ticker)

            def known() -> pd.DataFrame:
                picked = known_versions(full, self._reach, pd.Series(filed))
                picked = picked.drop(columns=[GRADE], errors="ignore")
                return picked if facts is None else self._with_sec(statement, picked, facts.known())

            return self._session.latest(
                ("statement_history_known", statement, ticker, missing_filing_lag_days),
                self._statement_state(filed, seen_at, facts),
                known,
            ).copy()
        full = self._cached(
            ("statement_history", statement, ticker, missing_filing_lag_days),
            lambda: self._lake.get_statement_history(
                statement, ticker, missing_filing_lag_days=missing_filing_lag_days
            ),
        )
        return _rows(full, _on_or_before(full["available_date"], self._filed_by))

    @timed("reading")
    def _read_get_statements_as_of(
        self, statement: str, ticker: str, as_of: Any, **kwargs: Any
    ) -> pd.DataFrame:
        day = self._filed_by if as_of is None else min(_day(as_of), self._filed_by)
        if self._versioned():
            kwargs["known_by"] = min(self._reach, as_datetime(day + timedelta(days=1)))
        rows = self._lake.get_statements_as_of(statement, ticker, day, **kwargs)
        return self._as_of_with_sec(statement, ticker, rows, day, **kwargs)

    def _as_of_with_sec(
        self,
        statement: str,
        ticker: str,
        rows: pd.DataFrame,
        day: date,
        *,
        frequency: str | None = None,
        exclude_flagged: bool = False,
        **_rest: Any,
    ) -> pd.DataFrame:
        """``rows`` of :meth:`get_statements_as_of` with the SEC's figures as
        filed in place (REQ-LEAD-HIST-12): only figures available by ``day``
        (filed the day before), of ``frequency`` when given, and none of a
        period the statement audit flagged when ``exclude_flagged`` says so.
        Newest period first, as the vendor read returns them."""
        from stonks.store.statement_sources import PERIOD_REACH_DAYS, sec_figures

        found = self._sec_facts(ticker)
        if found is None:
            return rows
        facts = found.known()
        facts = pd.DataFrame(facts.loc[pd.to_datetime(facts["filing_date"]) < pd.Timestamp(day)])
        figures = sec_figures(facts, statement, rows.columns)
        if not figures.empty and frequency is not None:
            figures = pd.DataFrame(figures.loc[figures["frequency"] == frequency])
        if not figures.empty and exclude_flagged:
            flags = self._lake.get_statement_flags(ticker, severity="error")
            ends = pd.to_datetime(figures["period_end"])
            for period, freq in zip(flags["period_end"], flags["frequency"], strict=True):
                off = (ends - pd.Timestamp(period)).abs() <= pd.Timedelta(days=PERIOD_REACH_DAYS)
                bad = off & (figures["frequency"] == str(freq))
                figures, ends = pd.DataFrame(figures.loc[~bad]), ends.loc[~bad]
        return self._overlaid(statement, rows, figures)

    def _statement(self, table: str, ticker: str) -> pd.DataFrame:
        """Rows filed before the decision day: a filing is used from the
        day after it (BE-22). Each period reads the version known then."""
        if self._versioned():
            picked, _ = self._merged_statement(table, ticker, with_sources=False)
            return picked
        full = self._cached((table, ticker), lambda: getattr(self._lake, f"get_{table}")(ticker))
        return _rows(full, self._filed(full))

    def _merged_statement(
        self, table: str, ticker: str, *, with_sources: bool
    ) -> tuple[pd.DataFrame, pd.DataFrame | None]:
        """The vendor's rows known at the decision with the SEC's figures as
        filed in place of its values (REQ-LEAD-HIST-12), and, ``with_sources``,
        where each value came from."""
        full = self._versions(table, ticker, 90, False)
        filing, ends, seen_at = self._cached(
            ("statement_stamps", table, ticker),
            lambda: tuple(_stamps(full, c) for c in ("filing_date", "period_end", KNOWN_AT)),
        )
        # as _filed: filed before the decision day, and the period has ended
        day_before = np.datetime64(self._filed_by - timedelta(days=1))
        filed = (filing <= day_before) & (ends <= np.datetime64(self._filed_by))
        facts = self._sec_facts(ticker)

        def merge() -> tuple[pd.DataFrame, pd.DataFrame | None]:
            return self._merge_known(
                table, full, pd.Series(filed), facts, with_sources=with_sources
            )

        if with_sources:
            return merge()
        merged, _ = self._session.latest(
            ("statement_known", table, ticker), self._statement_state(filed, seen_at, facts), merge
        )
        return merged.copy(), None

    def _merge_known(
        self,
        table: str,
        full: pd.DataFrame,
        filed: pd.Series,
        facts: _KnownFacts | None,
        *,
        with_sources: bool,
    ) -> tuple[pd.DataFrame, pd.DataFrame | None]:
        """The versions of ``full`` known at the decision among the rows
        ``filed`` allows, with the known SEC figures in place."""
        from stonks.store.statement_sources import overlay_sec_figures, sec_figures

        known = known_versions(full, self._reach, filed)
        grades = pd.Series(known[GRADE]) if GRADE in known.columns else None
        picked = known.drop(columns=["available_date", GRADE], errors="ignore")
        figures = (
            sec_figures(facts.known(), table, picked.columns)
            if facts is not None
            else pd.DataFrame()
        )
        return overlay_sec_figures(picked, figures, vendor_grades=grades, with_sources=with_sources)

    def _statement_state(
        self, filed: np.ndarray, seen_at: np.ndarray, facts: _KnownFacts | None
    ) -> tuple[bytes, ...]:
        """What a decision may read of one statement: the same state gives
        the same rows, so a run picks and merges them once per filing or
        new version, not once per decision."""
        seen = seen_at <= np.datetime64(self._reach)
        return (filed.tobytes(), seen.tobytes(), b"" if facts is None else facts.mask.tobytes())

    def _with_sec(self, table: str, rows: pd.DataFrame, facts: pd.DataFrame) -> pd.DataFrame:
        """``rows`` of the statement history with the SEC's figures as filed
        in place (REQ-LEAD-HIST-12), oldest period first as the history
        reads."""
        from stonks.store.statement_sources import sec_figures

        merged = self._overlaid(table, rows, sec_figures(facts, table, rows.columns))
        return merged.sort_values(["period_end", "frequency"], kind="stable").reset_index(drop=True)

    @staticmethod
    def _overlaid(table: str, rows: pd.DataFrame, figures: pd.DataFrame) -> pd.DataFrame:
        """``rows`` with ``figures`` in place, newest period first. A period
        only the SEC has is available from the day after its filing, as any
        filing is (BE-22)."""
        from stonks.store.statement_sources import overlay_sec_figures

        if figures.empty:
            return rows
        merged, _ = overlay_sec_figures(rows, figures, with_sources=False)
        if "available_date" in merged.columns:
            # as objects: with no vendor row at all, the empty column is a float
            available = pd.Series(merged["available_date"]).astype(object)
            missing = available.isna()
            if bool(missing.any()):
                filed = pd.to_datetime(merged.loc[missing, "filing_date"]) + pd.Timedelta(days=1)
                available.loc[missing] = [d.date() for d in filed]
                merged["available_date"] = available
        if "statement" in merged.columns:
            merged["statement"] = merged["statement"].astype(object).fillna(table)
        return merged

    def _sec_facts(self, ticker: str) -> _KnownFacts | None:
        """``ticker``'s figures as filed known at the decision, with the
        quarters that follow from them, or ``None`` for a non-US name or a
        lake that holds none."""
        from stonks.store.filed_quarters import with_worked_out_quarters
        from stonks.store.statement_sources import us_listed

        if not us_listed(ticker) or not callable(getattr(self._lake, "get_filed_facts", None)):
            return None

        def any_stored() -> bool:
            try:
                return not self._lake.sql("SELECT 1 FROM filed_fact_versions LIMIT 1").empty
            except Exception:  # an old lake without the table
                return False

        if not self._cached(("filed_facts_any",), any_stored):
            return None
        full, stamps, by_day = self._cached(
            ("filed_facts_of", ticker),
            lambda: _fact_stamps(with_worked_out_quarters(self._lake.get_filed_facts([ticker]))),
        )
        day, reach = np.datetime64(self._filed_by), np.datetime64(self._reach)
        mask = np.where(by_day, stamps <= day, stamps <= reach).astype(bool)
        return _KnownFacts(full, mask) if mask.any() else None

    def _read_statement_sources(self, table: str, ticker: str) -> pd.DataFrame:
        """Where each value of ``ticker``'s ``table`` a decision reads came
        from (REQ-LEAD-HIST-12): per period, frequency and line item, the
        source (``sec`` or ``vendor``), the filing's accession number (SEC
        only), its filing date and its evidence grade."""
        _, sources = self._merged_statement(table, ticker, with_sources=True)
        return sources if sources is not None else pd.DataFrame()

    def _read_statement_with_sources(
        self, statement: str, ticker: str, *, missing_filing_lag_days: int = 90
    ) -> tuple[pd.DataFrame, pd.DataFrame]:
        """``ticker``'s statement as known at the decision, newest period
        first, and where each value came from (as :meth:`statement_sources`).
        A row with no filing date is here too, from
        ``missing_filing_lag_days`` after its period end."""
        full = self._versions(statement, ticker, missing_filing_lag_days, True)
        filed = _on_or_before(pd.Series(full["available_date"]), self._filed_by)
        rows, sources = self._merge_known(
            statement, full, filed, self._sec_facts(ticker), with_sources=True
        )
        return rows, sources if sources is not None else pd.DataFrame()

    def _filed(self, frame: pd.DataFrame) -> pd.Series:
        """Rows filed before the decision day whose period has ended by it:
        a filing date before the period end is bad data, so the row waits
        for the period end, as ``available_date`` does."""
        filed = _on_or_before(pd.Series(frame["filing_date"]), self._filed_by - timedelta(days=1))
        return filed & _on_or_before(pd.Series(frame["period_end"]), self._filed_by)

    def _read_get_income_statement(self, ticker: str) -> pd.DataFrame:
        return self._statement("income_statement", ticker)

    def _read_get_balance_sheet(self, ticker: str) -> pd.DataFrame:
        return self._statement("balance_sheet", ticker)

    def _read_get_cash_flow_statement(self, ticker: str) -> pd.DataFrame:
        return self._statement("cash_flow_statement", ticker)

    def _read_get_analyst_forecasts(
        self, ticker: str, *, keep_known_at: bool = False
    ) -> pd.DataFrame:
        """Estimates as Stonks had seen them by the decision (DuckDB 037):
        per period the newest version seen by then, and nothing before the
        first stored version (REQ-LEAD-HIST-5). ``keep_known_at`` keeps when
        each was seen."""
        versions = self._cached(
            ("analyst_forecast_versions", ticker),
            lambda: self._lake.get_analyst_forecast_versions(ticker),
        )
        return estimates_known_by(versions, self._reach, keep_known_at=keep_known_at)

    def _read_get_analyst_ratings(self, ticker: str) -> pd.DataFrame:
        """Ratings by the day Stonks saw them."""
        return self._dated(
            ("analyst_ratings", ticker),
            lambda: self._lake.get_analyst_ratings(ticker),
            "snapshot_date",
        )

    def _read_get_institutional_holders(self, ticker: str) -> pd.DataFrame:
        """Holders whose reports were public: each row waits
        :data:`HOLDER_LAG_DAYS` after the period end it carries."""
        full = self._cached(
            ("holders_of", ticker), lambda: self._lake.get_institutional_holders(ticker)
        )
        if full.empty:
            return full
        lag = pd.to_timedelta(
            full["holder_kind"].map(HOLDER_LAG_DAYS).fillna(max(HOLDER_LAG_DAYS.values())),
            unit="D",
        )
        public = pd.to_datetime(full["snapshot_date"]) + lag
        return _rows(full, public <= pd.Timestamp(self._known))

    # ---- macro and dated metadata ------------------------------------------------------

    def _read_get_macro_series(
        self,
        country_iso: str,
        indicator: str,
        *,
        as_of: Any = None,
        publication_lag_days: int | None = None,
        stamped_at: str = "period_start",
        allow_shorter_lag: bool = False,
    ) -> pd.DataFrame:
        """Prints published by the decision day, each in the version known
        at the decision (P12, DuckDB 025): a revision counts once seen.
        With no lag each series takes its default (REQ-DATA-PIT-6)."""
        lag_key = (publication_lag_days, allow_shorter_lag)
        if callable(getattr(self._lake, "get_macro_series_versions", None)):
            versions = self._cached(
                ("macro_versions", country_iso, indicator, lag_key, stamped_at),
                lambda: self._lake.get_macro_series_versions(
                    country_iso,
                    indicator,
                    publication_lag_days=publication_lag_days,
                    stamped_at=stamped_at,
                    allow_shorter_lag=allow_shorter_lag,
                ),
            )
            published = _on_or_before(versions["available_date"], self._clamp_day(as_of))
            return known_versions(versions, self._reach, published, key=MACRO_KEY)
        full = self._cached(
            ("macro", country_iso, indicator, lag_key, stamped_at),
            lambda: self._lake.get_macro_series(
                country_iso,
                indicator,
                publication_lag_days=publication_lag_days,
                stamped_at=stamped_at,
                allow_shorter_lag=allow_shorter_lag,
            ),
        )
        return _rows(full, _on_or_before(full["available_date"], self._clamp_day(as_of)))

    def _dated(self, key: Hashable, load: Callable[[], pd.DataFrame], column: str) -> pd.DataFrame:
        full = self._cached(key, load)
        return _rows(full, _on_or_before(full[column], self._known))

    def _read_get_shares_outstanding(self, ticker: str) -> pd.DataFrame:
        """Share counts are dated by the period they describe and published
        with the filing weeks later, so each is hidden for
        :data:`SHARE_COUNT_LAG_DAYS` after its date (BE-32)."""
        full = self._cached(("shares", ticker), lambda: self._lake.get_shares_outstanding(ticker))
        cutoff = self._known - timedelta(days=SHARE_COUNT_LAG_DAYS)
        return _rows(full, _on_or_before(full["date"], cutoff))

    def _read_get_dividends(self, ticker: str) -> pd.DataFrame:
        return self._dated(
            ("dividends", ticker), lambda: self._lake.get_dividends(ticker), "ex_date"
        )

    # ---- filings (roadmap 23.13) -------------------------------------------------

    def _accepted(self, frame: pd.DataFrame) -> pd.Series:
        """Rows whose acceptance time is at or before the decision's close."""
        known = pd.to_datetime(frame["known_at"])
        return known.notna() & (known <= pd.Timestamp(self._reach))

    def _read_get_insider_transactions(self, ticker: str) -> pd.DataFrame:
        """The trades reported by the decision's close, each once: an
        amended line counts from the amendment's acceptance, and the line it
        replaces until then."""
        full = self._cached(
            ("insiders", ticker), lambda: self._lake.get_insider_transaction_versions(ticker)
        )
        by_filing = full["known_at"].isna() & _on_or_before(
            pd.Series(full["filing_date"]), self._filed_by - timedelta(days=1)
        )
        known = (self._accepted(full) | by_filing).to_numpy(dtype=bool)
        kept = _rows(full, pd.Series(standing(full, known), index=full.index))
        return kept.drop(columns=[REPLACED_BY])

    def _read_get_corporate_filings(self, tickers: Any = None, **kwargs: Any) -> pd.DataFrame:
        key = (
            "filings",
            tuple(tickers) if tickers is not None else None,
            repr(sorted(kwargs.items())),
        )
        full = self._cached(key, lambda: self._lake.get_corporate_filings(tickers, **kwargs))
        return full if full.empty else _rows(full, self._accepted(full))

    def _read_get_institutional_holdings(self, **kwargs: Any) -> pd.DataFrame:
        """The holdings that stood at the decision's close: a restatement
        counts from its acceptance, and what it replaces until then."""
        key = ("holdings", repr(sorted(kwargs.items())))
        full = self._cached(key, lambda: self._lake.get_institutional_holding_versions(**kwargs))
        if full.empty:
            return standing_lines(full, full)
        filers = sorted(set(full["filer_cik"]))
        reports = self._cached(
            ("holdings_reports", tuple(filers)),
            lambda: self._lake.get_institutional_reports(filers),
        )
        return standing_lines(
            _rows(full, self._accepted(full)), _rows(reports, self._accepted(reports))
        )

    def _read_get_filed_facts(self, tickers: Any = None, *, line_items: Any = None) -> pd.DataFrame:
        """Filed statement figures whose filing was accepted by the
        decision's close, or whose filing date is before the decision's day
        when no acceptance time is stored (``known_at`` is then the day
        after it, REQ-LEAD-HIST-9)."""
        key = (
            "filed_facts",
            tuple(tickers) if tickers is not None else None,
            tuple(line_items) if line_items is not None else None,
        )
        full = self._cached(key, lambda: self._lake.get_filed_facts(tickers, line_items=line_items))
        if full.empty:
            return full
        dated = full["known_at_basis"] == "filing_date"
        by_filing = dated & _on_or_before(
            pd.Series(full["filing_date"]), self._filed_by - timedelta(days=1)
        )
        return _rows(full, (~dated & self._accepted(full)) | by_filing)

    def _read_get_european_facts(self, tickers: Any = None) -> pd.DataFrame:
        """Yearly figures of EU and UK companies whose report the European
        filings index had added before the decision's day
        (REQ-LEAD-HIST-14)."""
        key = ("european_facts", tuple(tickers) if tickers is not None else None)
        full = self._cached(key, lambda: self._lake.get_european_facts(tickers))
        if full.empty:
            return full
        # known_at is a day, not a time: that day's own decision is the first
        known = pd.to_datetime(full["known_at"])
        return _rows(full, known <= pd.Timestamp(self._filed_by))

    # ---- earnings reports -------------------------------------------------------

    def _read_get_earnings_calendar(self, tickers: Any = None) -> pd.DataFrame:
        key = ("earnings", tuple(tickers) if tickers is not None else None)
        full = self._cached(key, lambda: self._lake.get_earnings_calendar(tickers))
        if full.empty:
            return full
        known = known_moments(full)
        return _rows(full, known.notna() & (known <= pd.Timestamp(self._reach)))

    def _read_get_earnings_calendar_as_known(self, tickers: Any = None) -> pd.DataFrame:
        """Upcoming and past reports as Stonks knew them at the decision's
        close: the report date and estimate of that moment, even when they
        moved later (REQ-UNIV-CAL-4)."""
        picked = list(tickers) if tickers is not None else None
        return self._lake.get_earnings_calendar_as_of(self._reach, picked)

    def _read_get_corporate_actions(self, tickers: list[str]) -> pd.DataFrame:
        key = ("corporate_actions", tuple(tickers))
        return self._dated(key, lambda: self._lake.get_corporate_actions(list(tickers)), "ex_date")

    def _read_get_bond_yields(self, ticker: str, *, as_of: Any = None) -> pd.DataFrame:
        full = self._cached(("bond_yields", ticker), lambda: self._lake.get_bond_yields(ticker))
        return _rows(full, _on_or_before(full["date"], self._clamp_day(as_of)))

    def _read_get_defi_tvl(self, chain: str, *, start: Any = None, end: Any = None) -> pd.DataFrame:
        full = self._cached(("defi_tvl", chain), lambda: self._lake.get_defi_tvl(chain))
        mask = _on_or_before(full["observation_date"], self._clamp_day(end))
        if start is not None:
            stamps = pd.to_datetime(full["observation_date"], errors="coerce")
            mask &= (stamps >= pd.Timestamp(_day(start))).astype(bool)
        return _rows(full, mask)

    # ---- universe membership ---------------------------------------------------------

    def _read_members_as_of(self, universe_id: str, as_of: Any) -> list[str]:
        return self._read_members_between(universe_id, as_of, as_of)

    @timed("reading")
    def _read_members_between(self, universe_id: str, start: Any, end: Any) -> list[str]:
        # a window reaching past the decision reads as the decision day
        return self._lake.members_between(universe_id, self._clamp_day(start), self._clamp_day(end))

    @timed("reading")
    def _read_get_universe_membership(
        self, universe_id: str | None = None, tickers: list[str] | None = None
    ) -> pd.DataFrame:
        frame: pd.DataFrame | None = self._lake.get_universe_membership(universe_id, tickers)
        if frame is None or frame.empty:
            return pd.DataFrame() if frame is None else frame
        out = _rows(frame, _on_or_before(pd.Series(frame["start_date"]), self._known))
        # an exit after the decision was not known yet: the span reads open
        unknown = ~_on_or_before(pd.Series(out["end_date"]), self._known)
        out["end_date"] = out["end_date"].astype(object).where(~unknown, None)
        return out

    def _read_universe_ids(self) -> list[str]:
        return self._lake.universe_ids()

    # ---- static profile data --------------------------------------------------------

    def _read_get_asset_classes(self, tickers: list[str]) -> dict[str, str]:
        return self._lake.get_asset_classes(tickers)

    @timed("reading")
    def _read_instrument_sectors(self, tickers: list[str]) -> pd.DataFrame:
        return self._lake.instrument_sectors(tickers)

    def _read_instrument_sector_versions(self, tickers: list[str]) -> pd.DataFrame:
        """The sector versions seen by the decision's close, plus each name's
        first version, which counts on every earlier day (lake migration 022:
        it is the oldest label there is)."""
        full = self._cached(
            ("instrument_sector_versions", tuple(tickers)),
            lambda: self._lake.instrument_sector_versions(tickers),
        )
        if full is None or full.empty:
            return pd.DataFrame(full)
        known = pd.to_datetime(full["known_at"]) <= pd.Timestamp(self._reach)
        first = ~full["id"].duplicated(keep="first")
        return _rows(full, (known | first).astype(bool))

    # ---- raw SQL -------------------------------------------------------------------

    @timed("reading")
    def _read_sql(self, query: str, params: list[Any] | None = None) -> pd.DataFrame:
        if not self._allow_raw:
            raise PointInTimeViolation(
                "raw sql() through a point-in-time lake can read the future; use a "
                "typed read (get_bars, get_statement_history, ...) or build the view "
                "with allow_raw=True"
            )
        return self._lake.sql(query, params)
