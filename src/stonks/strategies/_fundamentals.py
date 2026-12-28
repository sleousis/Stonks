"""Value and quality figures of one company, point in time (P12).

Shared by :class:`~stonks.strategies.examples.quality_value.QualityValue`
and the fundamentals indicators of
:class:`~stonks.strategies.rule_based.RuleStrategy`, so a rule and the
strategy read the same figure. Reads go through the lake they are given:
the engine and the tick hand strategies a ``PointInTimeLake``, which hides
filings and restatements nobody had seen at the decision.

A statement row is visible only from the day after its ``filing_date``, or
``period_end + missing_filing_lag_days`` when the filing date is unknown
(see :meth:`DuckDBLake.get_statement_history`). Flows are trailing twelve
months from the last four visible quarterlies, falling back to the latest
visible annual report when that is newer or the quarters are incomplete.
"""

from __future__ import annotations

import math
import weakref
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, time, timedelta
from typing import Any, cast

import numpy as np
import pandas as pd

from stonks.core.corporate_actions import Split
from stonks.core.interval import Interval
from stonks.features.library import ttm_from_quarters
from stonks.store.corporate_actions import LakeCorporateActions
from stonks.strategies._common import LakeBarCaches, as_datetime

#: The lake tables the figures come from (``BaseStrategy.data_tables``).
FUNDAMENTAL_TABLES = (
    "income_statement",
    "balance_sheet",
    "cash_flow_statement",
    "shares_outstanding",
)

#: Days after the period end a report with no filing date counts as public.
DEFAULT_FILING_LAG_DAYS = 90
#: Figures whose period ended longer ago than this are ignored.
DEFAULT_MAX_AGE_DAYS = 550

# A last close older than this (calendar days) means the name stopped
# trading (delisted, halted); its frozen price must not look like value.
MAX_PRICE_AGE_DAYS = 10

_INCOME_FLOWS = ("revenue", "cost_of_revenue", "gross_profit", "net_income")
_CASH_FLOWS = ("free_cash_flow", "operating_cash_flow", "capital_expenditures")
_BALANCE_ITEMS = (
    "total_stockholder_equity",
    "total_assets",
    "total_liabilities",
    "common_stock_shares_outstanding",
)
#: The columns the figures read, by statement table.
STATEMENT_ITEMS = {
    "income_statement": _INCOME_FLOWS,
    "balance_sheet": _BALANCE_ITEMS,
    "cash_flow_statement": _CASH_FLOWS,
}


@dataclass(frozen=True)
class _Snapshot:
    """Values from one statement as visible at some date, plus the period
    end they describe (for staleness checks)."""

    values: Mapping[str, float | None]
    period_end: date


@dataclass(frozen=True)
class CompanyFacts:
    """What the reports known at a decision say about a company, before its
    price: it changes only on the days :mod:`stonks.strategies.rules.company`
    lists."""

    net_income: float | None
    free_cash_flow: float | None
    shares: float | None
    roe: float | None
    gross_margin: float | None
    leverage: float | None

    def at_price(self, price: float | None) -> dict[str, float | None]:
        """Every figure at a ``price`` in the shares :attr:`shares` counts."""
        market_cap = None
        if price is not None and self.shares is not None:
            market_cap = price * self.shares
        leverage = self.leverage
        return {
            "market_cap": market_cap,
            "earnings_yield": _ratio(self.net_income, market_cap),
            "fcf_yield": _ratio(self.free_cash_flow, market_cap),
            "roe": self.roe,
            "gross_margin": self.gross_margin,
            "leverage": leverage,
            "low_leverage": None if leverage is None else 1.0 - 2.0 * min(leverage, 1.0),
        }


class _History:
    """One ticker's rows of one statement table, oldest period first."""

    def __init__(self, df: pd.DataFrame) -> None:
        self.frame = df.reset_index(drop=True)

        def column(name: str) -> list[Any]:
            return list(df[name]) if name in df else []

        self.available = np.array(
            [np.datetime64(d, "D") for d in column("available_date")], dtype="datetime64[D]"
        )
        self.period_end = column("period_end")
        self.frequency = np.asarray(column("frequency"), dtype=object)
        self.memo: dict[bytes, Any] = {}
        self._columns: dict[str, np.ndarray | None] = {}

    @classmethod
    def of_arrays(
        cls,
        available: np.ndarray,
        period_end: np.ndarray,
        frequency: np.ndarray,
        columns: Mapping[str, np.ndarray],
    ) -> _History:
        """The same from arrays (days for the dates), with no frame built."""
        hist = cls(pd.DataFrame(index=range(len(period_end))))
        hist.available = available.astype("datetime64[D]")
        hist.period_end = period_end.astype("datetime64[D]").tolist()
        hist.frequency = frequency
        hist._columns = dict(columns)
        return hist

    def visible(self, as_of: date) -> np.ndarray:
        return self.available <= np.datetime64(as_of, "D")

    def at(self, name: str, row: int) -> float | None:
        """The number of ``name`` in ``row``, ``None`` when there is none."""
        if name not in self._columns:
            held = name in self.frame.columns
            self._columns[name] = self.frame[name].to_numpy() if held else None
        values = self._columns[name]
        return None if values is None else _finite(values[row])

    def column(self, name: str) -> list[float | None]:
        """:meth:`at` for every row."""
        return [self.at(name, row) for row in range(len(self.frame))]


def _finite(v: Any) -> float | None:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _ratio(num: float | None, den: float | None) -> float | None:
    """``num / den`` for a strictly positive denominator, else ``None``."""
    if num is None or den is None or den <= 0:
        return None
    return num / den


class FundamentalsReader:
    """The figures of :meth:`metrics`, with each lake's statement history
    read once and kept while that lake (or view) lives."""

    def __init__(
        self,
        *,
        missing_filing_lag_days: int = DEFAULT_FILING_LAG_DAYS,
        max_statement_age_days: int = DEFAULT_MAX_AGE_DAYS,
        bar_caches: LakeBarCaches | None = None,
    ) -> None:
        self._lag_days = int(missing_filing_lag_days)
        self._max_age_days = int(max_statement_age_days)
        self._bar_caches = bar_caches if bar_caches is not None else LakeBarCaches()
        # lake -> {(table, ticker): _History}; weak so throwaway lakes
        # (permutation / perturbation copies) don't share or leak entries.
        self._histories: weakref.WeakKeyDictionary[Any, dict[tuple[str, str], Any]]
        self._histories = weakref.WeakKeyDictionary()

    def metrics(
        self,
        ticker: str,
        as_of: Any,
        lake: Any,
        *,
        price: float | None = None,
        priced_on: date | None = None,
    ) -> dict[str, float | None]:
        """The company's figures as known at ``as_of``, ``None`` where they
        cannot be computed and empty without a recent statement.

        ``price`` replaces the last daily close in the market cap. It is in
        the shares of ``priced_on`` (default: the day of ``as_of``), so a
        split between the two days does not distort the cap."""
        facts = self.facts(ticker, as_of, lake, priced_on=priced_on)
        if facts is None:
            return {}
        if price is None:
            price = self.last_price(lake, ticker, as_of, as_datetime(as_of).date())
        return facts.at_price(price)

    def facts(
        self, ticker: str, as_of: Any, lake: Any, *, priced_on: date | None = None
    ) -> CompanyFacts | None:
        """What the reports known at ``as_of`` say, with the share count in
        the shares of ``priced_on``; ``None`` without a recent statement."""
        day = as_datetime(as_of).date()
        oldest = day - timedelta(days=self._max_age_days)
        # Day-stamped rows are known once their day ends, so mid-session
        # only earlier days are known. Filing dates carry no time of day
        # (a report may land after the close), so a filing is used from the
        # day after it: ``available_date`` already holds that day (BE-22).
        known = day - timedelta(days=1) if is_intraday(as_of) else day

        def fresh(snap: _Snapshot | None) -> Mapping[str, float | None]:
            return snap.values if snap is not None and snap.period_end >= oldest else {}

        income = fresh(self.flows(lake, "income_statement", ticker, day, _INCOME_FLOWS))
        cash = fresh(self.flows(lake, "cash_flow_statement", ticker, day, _CASH_FLOWS))
        balance_snap = self.balance(lake, ticker, day)
        balance = fresh(balance_snap)
        if not (income or cash or balance):
            return None

        net_income = income.get("net_income")
        revenue = income.get("revenue")
        gross_profit = income.get("gross_profit")
        cost_of_revenue = income.get("cost_of_revenue")
        if gross_profit is None and revenue is not None and cost_of_revenue is not None:
            gross_profit = revenue - abs(cost_of_revenue)
        fcf = cash.get("free_cash_flow")
        operating = cash.get("operating_cash_flow")
        capex = cash.get("capital_expenditures")
        if fcf is None and operating is not None and capex is not None:
            fcf = operating - abs(capex)

        counted_on = balance_snap.period_end if balance and balance_snap is not None else None
        return CompanyFacts(
            net_income=net_income,
            free_cash_flow=fcf,
            shares=self.shares(
                lake, ticker, known, balance, counted_on=counted_on, priced_on=priced_on or day
            ),
            roe=_ratio(net_income, balance.get("total_stockholder_equity")),
            gross_margin=_ratio(gross_profit, revenue),
            leverage=_ratio(balance.get("total_liabilities"), balance.get("total_assets")),
        )

    def history(self, lake: Any, table: str, ticker: str) -> _History:
        try:
            per_lake = self._histories.setdefault(lake, {})
        except TypeError:  # lake can't be weakly referenced; skip the cache
            per_lake = {}
        key = (table, ticker)
        hist = per_lake.get(key)
        if hist is None:
            read = getattr(lake, "get_statement_history", None)
            if not callable(read):  # a bars-only lake: no company figures
                return _History(pd.DataFrame())
            rows = read(table, ticker, missing_filing_lag_days=self._lag_days)
            hist = _History(cast(pd.DataFrame, rows))
            per_lake[key] = hist
        return hist

    def flows(
        self, lake: Any, table: str, ticker: str, day: date, cols: tuple[str, ...]
    ) -> _Snapshot | None:
        hist = self.history(lake, table, ticker)
        visible = hist.visible(day)
        key = visible.tobytes()
        if key not in hist.memo:
            hist.memo[key] = _trailing_flows(hist, visible, cols)
        return hist.memo[key]

    def balance(self, lake: Any, ticker: str, day: date) -> _Snapshot | None:
        hist = self.history(lake, "balance_sheet", ticker)
        visible = hist.visible(day)
        key = visible.tobytes()
        if key not in hist.memo:
            idx = np.flatnonzero(visible)
            snap = None
            if len(idx):
                i = int(idx[-1])  # rows are ordered by period end
                snap = _Snapshot(
                    values={c: hist.at(c, i) for c in _BALANCE_ITEMS},
                    period_end=hist.period_end[i],
                )
            hist.memo[key] = snap
        return hist.memo[key]

    def last_price(self, lake: Any, ticker: str, as_of: Any, day: date) -> float | None:
        # The cache shows only daily bars complete at this decision (RS-03):
        # the day's own bar at a daily as_of, the previous session mid-session.
        last = self._bar_caches.for_lake(lake).last_close(ticker, Interval.DAY_1, as_of)
        if last is None:
            return None
        ts, close = last
        if (day - ts.date()).days > MAX_PRICE_AGE_DAYS or not close > 0:
            return None
        return close

    def shares(
        self,
        lake: Any,
        ticker: str,
        day: date,
        balance: Mapping[str, float | None],
        *,
        counted_on: date | None = None,
        priced_on: date | None = None,
    ) -> float | None:
        """The share count, in the shares of ``priced_on`` when given: a
        count from ``counted_on`` (the balance sheet's period end, or the
        share-count row's day) is scaled by the splits after it, as the raw
        price it multiplies already is."""
        shares = balance.get("common_stock_shares_outstanding")
        if shares is not None and shares > 0:
            return shares * self._split_factor(lake, ticker, counted_on, priced_on)
        # Fallback: the share-count table, lagged like an unfiled statement
        # and subject to the same staleness limit as the statements.
        lag = timedelta(days=self._lag_days)
        oldest = day - timedelta(days=self._max_age_days)
        hist = self._history_shares(lake, ticker)
        for d, s in reversed(hist):
            if d + lag <= day:
                fresh = d >= oldest and s is not None and s > 0
                if not fresh or s is None:
                    return None
                return s * self._split_factor(lake, ticker, _as_day(d), priced_on)
        return None

    def _split_factor(
        self, lake: Any, ticker: str, since: date | None, until: date | None
    ) -> float:
        """Product of the split ratios with ``since < ex_date <= until``."""
        if since is None or until is None:
            return 1.0
        since, until = _as_day(since), _as_day(until)
        if until <= since:
            return 1.0
        factor = 1.0
        for event in self._splits(lake, ticker):
            if since < event.ex_date <= until:
                factor *= event.ratio
        return factor

    def _splits(self, lake: Any, ticker: str) -> list[Split]:
        try:
            per_lake = self._histories.setdefault(lake, {})
        except TypeError:
            per_lake = {}
        key = ("splits", ticker)
        if key not in per_lake:
            events = LakeCorporateActions(lake).load([ticker]).for_ticker(ticker)
            per_lake[key] = [e for e in events if isinstance(e, Split)]
        return per_lake[key]

    def _history_shares(self, lake: Any, ticker: str) -> list[tuple[date, float | None]]:
        try:
            per_lake = self._histories.setdefault(lake, {})
        except TypeError:
            per_lake = {}
        key = ("shares_outstanding", ticker)
        if key not in per_lake:
            df = lake.get_shares_outstanding(ticker)
            per_lake[key] = [(d, _finite(s)) for d, s in zip(df["date"], df["shares"], strict=True)]
        return per_lake[key]


def _as_day(value: Any) -> date:
    if type(value) is date:
        return value
    return cast(date, pd.Timestamp(value).date())


def is_intraday(as_of: Any) -> bool:
    """A daily as_of (a date or a midnight bar stamp) is read after that
    day's close; any later time of day is mid-session. Equity sessions never
    have intraday bars stamped at 00:00, so midnight is unambiguous for this
    equity-only strategy."""
    return as_datetime(as_of).time() != time.min


def _trailing_flows(hist: _History, visible: np.ndarray, cols: tuple[str, ...]) -> _Snapshot | None:
    """TTM from the last four visible quarterlies, or the latest visible
    annual report when it is newer or the quarters don't add up to a TTM."""
    quarters = np.flatnonzero(visible & (hist.frequency == "Q"))
    annuals = np.flatnonzero(visible & (hist.frequency == "A"))

    ttm: _Snapshot | None = None
    if len(quarters) >= 4:
        last4 = quarters[-4:]
        ends = [hist.period_end[i] for i in last4]
        values = {c: ttm_from_quarters(ends, [hist.at(c, i) for i in last4]) for c in cols}
        if any(v is not None for v in values.values()):
            ttm = _Snapshot(values=values, period_end=ends[-1])

    annual: _Snapshot | None = None
    if len(annuals):
        i = int(annuals[-1])
        annual = _Snapshot(values={c: hist.at(c, i) for c in cols}, period_end=hist.period_end[i])

    if ttm is not None and (annual is None or ttm.period_end >= annual.period_end):
        return ttm
    return annual
