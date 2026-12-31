"""What a screen reads from the lake, loaded once per screen and date.

Everything is point in time (P12): bars up to the date, the statement
version known on it, usable from the day after its filing date (a missing
filing date counts as the period end plus :data:`FILING_LAG_DAYS`), dividends with an ex date on or before
it. A ticker whose last daily bar is more than :data:`STALE_DAYS` old has
no price on the date, so it has no price metric either.

The built-in metrics read set-based aggregates (:attr:`ScreenData.price_stats`
and :attr:`ScreenData.income`): one DuckDB query for all tickers, never a
Python loop per ticker (roadmap 20.11). :attr:`ScreenData.bars` and
:attr:`ScreenData.adjusted` stay for metrics that need the raw series. They
load only when such a metric asks.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from datetime import date, datetime, time, timedelta
from functools import cached_property
from typing import TYPE_CHECKING, Any, cast

import numpy as np
import pandas as pd

from stonks.core.corporate_actions import CorporateActions, Split, split_adjusted_cash
from stonks.core.interval import Interval
from stonks.features.price_adjustment import volume_against_price_sql
from stonks.store.bars import bars_relation
from stonks.store.duck import registered

if TYPE_CHECKING:  # pragma: no cover
    from stonks.factors.base import Factor
    from stonks.screener.metrics.base import ScreenMetric
    from stonks.store.lake import DuckDBLake

#: Calendar days of bars loaded before the date (a year of sessions plus room).
BAR_LOOKBACK_DAYS = 400
#: What ``beta`` measures against unless a screen names another.
BETA_BENCHMARK = "SPY.US"
#: A last bar older than this many days means no price on the date.
STALE_DAYS = 10
#: Days after the period end a statement counts as known when the vendor
#: gave no filing date (the lake's point-in-time default).
FILING_LAG_DAYS = 90
#: A stored market cap older than this many days is not used.
MARKET_CAP_MAX_AGE_DAYS = 10
#: Sessions in a month, a quarter, half a year and a year.
MONTH, QUARTER, HALF, YEAR = 21, 63, 126, 252
#: The trailing-return lags :attr:`ScreenData.price_stats` carries.
PRICE_LAGS = (MONTH, QUARTER, HALF, YEAR)
#: Sessions in the dollar volume average.
DOLLAR_VOLUME_SESSIONS = 20
#: Fewest prices a volatility needs.
MIN_VOL_PRICES = 21
#: Most days four quarters of a trailing sum may span, end to end.
TTM_MAX_SPAN_DAYS = 300
#: The moving averages :attr:`ScreenData.technical_stats` carries.
SMA_WINDOWS = (20, 50, 200)
#: Sessions of the RSI and of the average true range.
RSI_SESSIONS = ATR_SESSIONS = 14
#: Prices the RSI's Wilder smoothing runs over (its start fades out long before).
RSI_HISTORY = 250
#: Sessions of the average volume relative volume compares with.
RELATIVE_VOLUME_SESSIONS = 20
#: Daily returns a beta is fitted on, and the fewest it needs.
BETA_SESSIONS, MIN_BETA_RETURNS = YEAR, 60

#: When a statement row counts as known on the date (P12).
_KNOWN = f"COALESCE(filing_date, CAST(period_end + INTERVAL {FILING_LAG_DAYS} DAY AS DATE))"
_BALANCE_COLS = (
    "currency",
    "total_stockholder_equity",
    "short_long_term_debt_total",
    "long_term_debt",
    "short_term_debt",
    "common_stock_shares_outstanding",
)


#: Marks a statement row the vendor has (:meth:`ScreenData._with_sec_figures`).
VENDOR_ROW = "vendor_row"


def finite(values: dict[str, Any]) -> dict[str, float]:
    """``values`` without missing, infinite or non-numeric entries."""
    out: dict[str, float] = {}
    for ticker, value in values.items():
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out[ticker] = number
    return out


def _currencies(frame: pd.DataFrame) -> dict[str, str]:
    """``{ticker: currency}`` from a frame indexed by ticker, leaving out
    rows with no currency."""
    if frame.empty or "currency" not in frame:
        return {}
    return {
        str(t): str(c).strip()
        for t, c in frame["currency"].items()
        if isinstance(c, str) and c.strip()
    }


def _nan_null(col: str) -> str:
    """``col`` with NaN read as missing, as pandas does."""
    return f"CASE WHEN isnan({col}) THEN NULL ELSE {col} END"


def reads_statements(factor: Factor) -> bool:
    """``factor`` reads a company's statements, itself or through one of
    the factors of a ranking system."""
    from stonks.factors.sources import statement_tables

    return bool(statement_tables(factor))


class ScreenData:
    """Lazy, cached inputs of one screen on one date."""

    def __init__(
        self,
        lake: DuckDBLake,
        tickers: Sequence[str],
        as_of: date,
        *,
        base_currency: str | None = None,
        beta_benchmark: str = BETA_BENCHMARK,
        rankings: Mapping[str, str] | None = None,
        metrics: Sequence[str] = (),
    ) -> None:
        self.lake = lake
        #: The ranking systems the screen names, written out whole.
        self.rankings = dict(rankings or {})
        #: The metrics the screen names: their formulas share one read.
        self.metrics = tuple(metrics)
        self.tickers = list(dict.fromkeys(tickers))
        self.as_of = as_of
        #: Money metrics are converted to this currency (REQ-UNIV-SCR-9);
        #: ``None`` keeps each instrument's own currency.
        self.base_currency = base_currency
        #: Tickers a money metric dropped because no FX rate converts their
        #: currency on the date (never guessed).
        self.fx_missing: set[str] = set()
        #: The instrument ``beta`` measures against (REQ-UNIV-SCR-7).
        self.beta_benchmark = beta_benchmark
        #: The newest statement period each statement read found (SCR-14).
        self._statement_ends: list[date] = []
        self._values: dict[str, dict[str, float]] = {}

    def metric(self, metric_id: str) -> dict[str, float]:
        """The values of one registered metric (cached), money metrics in
        :attr:`base_currency` when one is set."""
        if metric_id not in self._values:
            metric = self._metric(metric_id)
            values = finite(metric.compute(self))
            if self.base_currency is not None and metric.unit == "money":
                values = self.to_base(values)
            self._values[metric_id] = values
        return self._values[metric_id]

    def _metric(self, metric_id: str) -> ScreenMetric:
        from stonks.screener.factor_metric import ranking_metric
        from stonks.screener.registry import metric_for

        return ranking_metric(metric_id, self.rankings) or metric_for(metric_id)

    @cached_property
    def currencies(self) -> dict[str, str]:
        """``{ticker: currency}`` as the lake stores it (``GBX`` for pence)."""
        if not self.tickers:
            return {}
        rows = self.lake.con.execute(
            "SELECT id, currency FROM instruments WHERE id = ANY(?) AND currency IS NOT NULL",
            [self.tickers],
        ).fetchall()
        return {str(r[0]): str(r[1]) for r in rows if str(r[1]).strip()}

    @cached_property
    def _fx(self) -> Any:
        from stonks.fx.rates import load_fx_rates

        wanted = {*self.currencies.values(), self.base_currency or "USD"}
        return load_fx_rates(self.lake, wanted, end=self.as_of)

    def to_base(self, values: dict[str, float]) -> dict[str, float]:
        """``values`` in :attr:`base_currency` at the rate known on the date.
        Minor units (``GBX``) are scaled to the major unit first. A ticker
        with no stored currency counts as already in the base currency."""
        base = cast(str, self.base_currency)
        out: dict[str, float] = {}
        for ticker, value in values.items():
            currency = self.currencies.get(ticker, base)
            converted = self._fx.convert(value, currency, base, self.as_of)
            if converted is None:
                self.fx_missing.add(ticker)
                continue
            out[ticker] = converted
        return out

    # ---- bars ------------------------------------------------------------------------

    def _bar_window(self) -> list[Any]:
        """Parameters that pick the fresh daily bars up to the date."""
        start = datetime.combine(
            self.as_of - timedelta(days=BAR_LOOKBACK_DAYS), datetime.min.time()
        )
        end = datetime.combine(self.as_of + timedelta(days=1), datetime.min.time())
        fresh = datetime.combine(self.as_of - timedelta(days=STALE_DAYS), datetime.min.time())
        return [str(Interval.DAY_1), self.tickers, start, end, fresh]

    @cached_property
    def bars(self) -> pd.DataFrame:
        """Daily bars (``ticker, day, close, adj_close, volume``) of the
        tickers that still traded near the date, oldest first. The built-in
        metrics never load it (see :attr:`price_stats`)."""
        cols = ["ticker", "day", "close", "adj_close", "volume"]
        if not self.tickers:
            return pd.DataFrame(columns=cols)
        df = self.lake.con.execute(
            f"""SELECT ticker, CAST(timestamp AS DATE) AS day, close, adj_close, volume
                 FROM {bars_relation(self.lake, self.tickers, Interval.DAY_1)}
                WHERE interval = ? AND ticker = ANY(?) AND timestamp >= ? AND timestamp < ?
              QUALIFY max(timestamp) OVER (PARTITION BY ticker) >= ?
                ORDER BY ticker, timestamp""",
            self._bar_window(),
        ).df()
        return df if not df.empty else pd.DataFrame(columns=cols)

    @cached_property
    def adjusted(self) -> dict[str, np.ndarray]:
        """Adjusted closes per ticker, oldest first (the close where the
        vendor gave no adjusted one)."""
        df = self.bars
        if df.empty:
            return {}
        price = df["adj_close"].where(df["adj_close"].notna(), df["close"])
        frame = df.assign(price=price).dropna(subset=["price"])
        return {str(t): g["price"].to_numpy(dtype=float) for t, g in frame.groupby("ticker")}

    @cached_property
    def price_stats(self) -> pd.DataFrame:
        """Price aggregates of every fresh ticker from one query, indexed by
        ticker: ``last_close`` (the last close), ``dollar_volume`` (mean
        close times volume of the last :data:`DOLLAR_VOLUME_SESSIONS`
        sessions), ``traded_value_median`` (their median, which one block
        trade cannot lift), ``price`` (the last adjusted close, the close where the
        vendor gave none), ``price_<n>`` (the adjusted close ``n`` sessions
        before, for each of :data:`PRICE_LAGS`), ``last_bar`` (the time of
        the last bar), ``high_252``,
        ``volatility`` (annualised, over :data:`QUARTER` sessions), and the
        counts the metrics check (``n_prices``, ``n_vol``, ``low_vol``)."""
        if not self.tickers:
            return pd.DataFrame()
        lags = ", ".join(f"max(price) FILTER (WHERE rn = {n + 1}) AS price_{n}" for n in PRICE_LAGS)
        df = self.lake.con.execute(
            f"""WITH b AS (
                    SELECT ticker, timestamp, {_nan_null("close")} AS close,
                           {_nan_null("adj_close")} AS adj_close, volume
                      FROM {bars_relation(self.lake, self.tickers, Interval.DAY_1)}
                     WHERE interval = ? AND ticker = ANY(?) AND timestamp >= ? AND timestamp < ?
                   QUALIFY max(timestamp) OVER (PARTITION BY ticker) >= ?
                ),
                p AS (
                    SELECT ticker, price,
                           row_number() OVER w AS rn,
                           CASE WHEN price > 0 THEN ln(price) END
                             - CASE WHEN lead(price) OVER w > 0 THEN ln(lead(price) OVER w) END
                             AS log_return
                      FROM (SELECT ticker, timestamp, COALESCE(adj_close, close) AS price
                              FROM b WHERE COALESCE(adj_close, close) IS NOT NULL)
                    WINDOW w AS (PARTITION BY ticker ORDER BY timestamp DESC)
                ),
                prices AS (
                    SELECT ticker,
                           count(*) AS n_prices,
                           max(price) FILTER (WHERE rn = 1) AS price,
                           {lags},
                           max(price) FILTER (WHERE rn <= {YEAR}) AS high_252,
                           count(*) FILTER (WHERE rn <= {QUARTER + 1}) AS n_vol,
                           min(price) FILTER (WHERE rn <= {QUARTER + 1}) AS low_vol,
                           stddev_samp(log_return) FILTER (WHERE rn <= {QUARTER})
                             * sqrt({YEAR}) AS volatility
                      FROM p GROUP BY ticker
                ),
                closes AS (
                    SELECT ticker, arg_max(close, timestamp) AS last_close,
                           max(timestamp) AS last_bar
                      FROM b WHERE close IS NOT NULL GROUP BY ticker
                ),
                traded AS (
                    SELECT ticker, avg(close * volume) AS dollar_volume,
                           median(close * volume) AS traded_value_median
                      FROM (SELECT ticker, close, volume,
                                   row_number() OVER (
                                       PARTITION BY ticker ORDER BY timestamp DESC) AS rn
                              FROM b WHERE close IS NOT NULL AND volume IS NOT NULL)
                     WHERE rn <= {DOLLAR_VOLUME_SESSIONS}
                     GROUP BY ticker
                )
                SELECT COALESCE(p.ticker, c.ticker, t.ticker) AS ticker,
                       c.last_close, c.last_bar, t.dollar_volume,
                       t.traded_value_median, p.* EXCLUDE (ticker)
                  FROM prices p
                  FULL JOIN closes c ON c.ticker = p.ticker
                  FULL JOIN traded t ON t.ticker = COALESCE(p.ticker, c.ticker)""",
            self._bar_window(),
        ).df()
        return df.set_index("ticker") if not df.empty else pd.DataFrame()

    @cached_property
    def technical_stats(self) -> pd.DataFrame:
        """Technical aggregates of every fresh ticker from one query, indexed
        by ticker (REQ-UNIV-SCR-7): ``price`` (the last adjusted close),
        ``sma_<n>`` and ``n_sma_<n>`` (the mean adjusted close of the last
        ``n`` sessions and how many there were, for :data:`SMA_WINDOWS`),
        ``volume_1`` and ``volume_avg`` (the last session's volume and the
        mean of the :data:`RELATIVE_VOLUME_SESSIONS` before it, in the shares
        of the adjusted prices, with ``n_volume``), ``atr`` (the mean true range of the last
        :data:`ATR_SESSIONS` sessions, raw prices, with ``n_atr``),
        ``last_close``, ``last_bar``, and ``prices`` (the last :data:`RSI_HISTORY` adjusted
        closes, oldest first, for the RSI)."""
        if not self.tickers:
            return pd.DataFrame()
        smas = ", ".join(
            f"avg(price) FILTER (WHERE rn <= {n}) AS sma_{n},"
            f" count(*) FILTER (WHERE rn <= {n}) AS n_sma_{n}"
            for n in SMA_WINDOWS
        )
        volume_rows = f"rn BETWEEN 2 AND {RELATIVE_VOLUME_SESSIONS + 1}"
        # one share count for the whole window: a split inside it is no surge
        shares = volume_against_price_sql("volume", "close", "adj_close")
        true_range = "greatest(high - low, abs(high - prev_close), abs(low - prev_close))"
        atr_rows = (
            f"rn <= {ATR_SESSIONS} AND high IS NOT NULL AND low IS NOT NULL"
            " AND prev_close IS NOT NULL"
        )
        df = self.lake.con.execute(
            f"""WITH b AS (
                    SELECT ticker, timestamp, {_nan_null("close")} AS close,
                           {_nan_null("adj_close")} AS adj_close,
                           {_nan_null("high")} AS high, {_nan_null("low")} AS low, volume
                      FROM {bars_relation(self.lake, self.tickers, Interval.DAY_1)}
                     WHERE interval = ? AND ticker = ANY(?) AND timestamp >= ? AND timestamp < ?
                   QUALIFY max(timestamp) OVER (PARTITION BY ticker) >= ?
                ),
                r AS (
                    SELECT ticker, timestamp, COALESCE(adj_close, close) AS price, close,
                           high, low, {shares} AS volume,
                           row_number() OVER w AS rn,
                           lead(close) OVER w AS prev_close
                      FROM b WHERE COALESCE(adj_close, close) IS NOT NULL
                    WINDOW w AS (PARTITION BY ticker ORDER BY timestamp DESC)
                )
                SELECT ticker,
                       max(price) FILTER (WHERE rn = 1) AS price,
                       max(close) FILTER (WHERE rn = 1) AS last_close,
                       max(timestamp) AS last_bar,
                       {smas},
                       max(volume) FILTER (WHERE rn = 1) AS volume_1,
                       avg(volume) FILTER (WHERE {volume_rows}) AS volume_avg,
                       count(volume) FILTER (WHERE {volume_rows}) AS n_volume,
                       avg({true_range}) FILTER (WHERE {atr_rows}) AS atr,
                       count(*) FILTER (WHERE {atr_rows}) AS n_atr,
                       list(price ORDER BY timestamp) FILTER (WHERE rn <= {RSI_HISTORY})
                         AS prices
                  FROM r GROUP BY ticker""",
            self._bar_window(),
        ).df()
        return df.set_index("ticker") if not df.empty else pd.DataFrame()

    def distance_from_sma(self, sessions: int) -> dict[str, float]:
        """The last adjusted close against its ``sessions``-session simple
        average (one of :data:`SMA_WINDOWS`), for tickers with that much
        history."""
        stats = self.technical_stats
        if stats.empty:
            return {}
        sma = stats[f"sma_{sessions}"]
        ok = (stats[f"n_sma_{sessions}"] >= sessions) & (sma > 0)
        return finite((stats["price"] / sma - 1.0).where(ok).to_dict())

    @property
    def relative_volume(self) -> dict[str, float]:
        """The last session's volume over the mean of the sessions before."""
        stats = self.technical_stats
        if stats.empty:
            return {}
        ok = (stats["n_volume"] >= RELATIVE_VOLUME_SESSIONS) & (stats["volume_avg"] > 0)
        return finite((stats["volume_1"] / stats["volume_avg"]).where(ok).to_dict())

    @property
    def atr_pct(self) -> dict[str, float]:
        """The mean true range of the last :data:`ATR_SESSIONS` sessions over
        the last close."""
        stats = self.technical_stats
        if stats.empty:
            return {}
        ok = (stats["n_atr"] >= ATR_SESSIONS) & (stats["last_close"] > 0)
        return finite((stats["atr"] / stats["last_close"]).where(ok).to_dict())

    @property
    def rsi(self) -> dict[str, float]:
        """Wilder's :data:`RSI_SESSIONS`-session RSI of adjusted closes, 0 to
        100, run over the last :data:`RSI_HISTORY` prices. No value without
        :data:`RSI_SESSIONS` changes, or when the price never moved."""
        stats = self.technical_stats
        if stats.empty:
            return {}
        names = [str(t) for t in stats.index]
        series = [np.asarray(p if p is not None else [], dtype=float) for p in stats["prices"]]
        width = max((len(p) for p in series), default=0)
        if width <= RSI_SESSIONS:
            return {}
        # right-aligned, so every row ends on the screen date
        grid = np.full((len(series), width), np.nan)
        for i, p in enumerate(series):
            if len(p):
                grid[i, width - len(p) :] = p
        change = np.diff(grid, axis=1)
        gain, loss = np.clip(change, 0, None), np.clip(-change, 0, None)
        avg_gain = np.full(len(series), np.nan)
        avg_loss = np.full(len(series), np.nan)
        seen = np.zeros(len(series), dtype=int)
        alpha = 1.0 / RSI_SESSIONS
        for j in range(change.shape[1]):
            g, lo = gain[:, j], loss[:, j]
            has = ~np.isnan(g)
            first = has & np.isnan(avg_gain)
            avg_gain = np.where(first, g, avg_gain)
            avg_loss = np.where(first, lo, avg_loss)
            later = has & ~first
            avg_gain = np.where(later, avg_gain + alpha * (g - avg_gain), avg_gain)
            avg_loss = np.where(later, avg_loss + alpha * (lo - avg_loss), avg_loss)
            seen += has
        total = avg_gain + avg_loss
        with np.errstate(divide="ignore", invalid="ignore"):
            value = np.where((seen >= RSI_SESSIONS) & (total > 0), 100.0 * avg_gain / total, np.nan)
        return finite(dict(zip(names, value.tolist(), strict=True)))

    @cached_property
    def beta(self) -> dict[str, float]:
        """The slope of each ticker's daily returns on :attr:`beta_benchmark`'s
        over the last :data:`BETA_SESSIONS` sessions both traded, adjusted
        closes, for fresh tickers with at least :data:`MIN_BETA_RETURNS`
        returns in common. No benchmark bars: no beta."""
        fresh = self.technical_stats
        if fresh.empty:
            return {}
        names = [str(t) for t in fresh.index]
        everyone = list(dict.fromkeys([*names, self.beta_benchmark]))
        start, end = self._bar_window()[2:4]
        rows = self.lake.con.execute(
            f"""WITH b AS (
                    SELECT ticker, timestamp,
                           COALESCE({_nan_null("adj_close")}, {_nan_null("close")}) AS price
                      FROM {bars_relation(self.lake, everyone, Interval.DAY_1)}
                     WHERE interval = ? AND ticker = ANY(?) AND timestamp >= ? AND timestamp < ?
                ),
                r AS (
                    SELECT ticker, timestamp,
                           price / lag(price) OVER w - 1 AS ret,
                           row_number() OVER (PARTITION BY ticker ORDER BY timestamp DESC) AS rn
                      FROM b WHERE price > 0
                    WINDOW w AS (PARTITION BY ticker ORDER BY timestamp)
                ),
                m AS (SELECT timestamp, ret FROM r WHERE ticker = ? AND ret IS NOT NULL)
                SELECT r.ticker,
                       covar_samp(r.ret, m.ret) / NULLIF(var_samp(m.ret), 0) AS beta,
                       count(*) AS n
                  FROM r JOIN m ON m.timestamp = r.timestamp
                 WHERE r.rn <= {BETA_SESSIONS} AND r.ret IS NOT NULL AND r.ticker = ANY(?)
                 GROUP BY r.ticker""",
            [str(Interval.DAY_1), everyone, start, end, self.beta_benchmark, names],
        ).fetchall()
        return finite({str(t): b for t, b, n in rows if n >= MIN_BETA_RETURNS})

    # ---- freshness (REQ-UNIV-SCR-14) ------------------------------------------------------

    def values_of(self, factor: Factor) -> dict[str, float]:
        """A factor's values at the close of the date (P12). The factor
        reads the lake itself, so what it read is noted here for
        :attr:`last_bar_date` and :attr:`last_statement_date`
        (REQ-UNIV-SCR-14)."""
        if not self.tickers:
            return {}
        values = self._formulas.get(factor.id)
        if values is None:
            values = factor.values_at(self.lake, self.tickers, self._decision)
        if factor.kind == "fundamental" or reads_statements(factor):
            _ = self.income
        if factor.kind != "fundamental":
            _ = self.price_stats
        return values

    @property
    def _decision(self) -> datetime:
        return datetime.combine(self.as_of, time())

    @cached_property
    def _formulas(self) -> dict[str, dict[str, float]]:
        """The values of every formula factor among :attr:`metrics`, from one
        read of the bars."""
        from stonks.factors.base import factor_values, shared_formula

        named = [self._metric(m).factor for m in self.metrics]
        formulas = {f.id: f for f in named if f is not None and shared_formula(f) is not None}
        found = factor_values(list(formulas.values()), self.lake, self.tickers, self._decision)
        return dict(zip(formulas, found, strict=True))

    @property
    def last_bar_date(self) -> date | None:
        """The newest daily bar any candidate had on the date, when prices
        were read."""
        days: list[date] = []
        for name in ("price_stats", "technical_stats"):
            stats = self.__dict__.get(name)
            if stats is None or stats.empty or "last_bar" not in stats:
                continue
            newest = pd.to_datetime(stats["last_bar"]).max()
            if not pd.isna(newest):
                days.append(newest.date())
        return max(days, default=None)

    @property
    def last_statement_date(self) -> date | None:
        """The newest statement period read, when statements were read."""
        return max(self._statement_ends, default=None)

    def trailing_return(self, sessions: int) -> dict[str, float]:
        """The adjusted return over the last ``sessions`` sessions (one of
        :data:`PRICE_LAGS`), for tickers with that much history."""
        stats = self.price_stats
        if stats.empty:
            return {}
        then = stats[f"price_{sessions}"]
        ok = (stats["n_prices"] > sessions) & (then > 0)
        return finite((stats["price"] / then - 1.0).where(ok).to_dict())

    @property
    def volatility(self) -> dict[str, float]:
        """Annualised volatility of daily log returns over :data:`QUARTER`
        sessions, when there are enough prices and all are positive."""
        stats = self.price_stats
        if stats.empty:
            return {}
        ok = (stats["n_vol"] >= MIN_VOL_PRICES) & (stats["low_vol"] > 0)
        return finite(stats["volatility"].where(ok).to_dict())

    @property
    def from_high(self) -> dict[str, float]:
        """The last adjusted close against the highest of the last year."""
        stats = self.price_stats
        if stats.empty:
            return {}
        ok = stats["high_252"] > 0
        return finite((stats["price"] / stats["high_252"] - 1.0).where(ok).to_dict())

    @property
    def dollar_volume(self) -> dict[str, float]:
        return self.column(self.price_stats, "dollar_volume")

    @property
    def traded_value_median(self) -> dict[str, float]:
        return self.column(self.price_stats, "traded_value_median")

    @property
    def last_close(self) -> dict[str, float]:
        return self.column(self.price_stats, "last_close")

    # ---- statements --------------------------------------------------------------------

    def _statement(self, table: str, cols: Sequence[str]) -> pd.DataFrame:
        """Per period, the version known on the date (P12): a version counts
        from the day after its filing (``period_end`` plus
        :data:`FILING_LAG_DAYS` when the vendor gave none), and a
        restatement Stonks saw after the date is not used. The same rule as
        ``DuckDBLake.get_statements_as_of``, for many tickers at once."""
        from stonks.core.timeutil import day_start
        from stonks.store.statement_versions import known_versions

        picked = ", ".join(cols)
        current = ", ".join(f"c.{c}" for c in cols)
        versions = f"{table}_versions"
        df = self.lake.con.execute(
            f"""WITH v AS (
                    SELECT ticker, period_end, frequency, filing_date, known_at, {picked}
                      FROM {versions} WHERE ticker = ANY(?)
                    UNION ALL BY NAME
                    SELECT c.ticker, c.period_end, c.frequency, c.filing_date,
                           CAST(COALESCE(c.filing_date, c.period_end) AS TIMESTAMP) AS known_at,
                           {current}
                      FROM {table} c
                     WHERE c.ticker = ANY(?)
                       AND NOT EXISTS (SELECT 1 FROM {versions} x
                                        WHERE x.ticker = c.ticker
                                          AND x.period_end = c.period_end
                                          AND x.frequency = c.frequency)
                )
                SELECT *,
                       CAST(GREATEST(COALESCE(filing_date + INTERVAL 1 DAY,
                                              period_end + to_days(CAST(? AS INTEGER))),
                                     period_end) AS DATE) AS available_date
                  FROM v
                 ORDER BY ticker, period_end, frequency, known_at""",
            [self.tickers, self.tickers, FILING_LAG_DAYS],
        ).df()
        columns = ["ticker", "period_end", "frequency", *cols]
        if df.empty:
            out = pd.DataFrame(columns=columns)
        else:
            filed = pd.to_datetime(df["available_date"]) <= pd.Timestamp(self.as_of)
            known = known_versions(df, day_start(self.as_of + timedelta(days=1)), filed)
            out = cast(pd.DataFrame, known[columns])
        out = self._with_sec_figures(table, out.assign(**{VENDOR_ROW: True}))
        if not out.empty:
            newest = pd.to_datetime(out["period_end"]).max()
            if not pd.isna(newest):
                self._statement_ends.append(newest.date())
        return out.sort_values(by=["ticker", "period_end"], ascending=[True, False]).reset_index(
            drop=True
        )

    def _with_sec_figures(self, table: str, rows: pd.DataFrame) -> pd.DataFrame:
        """Statement ``rows`` with each value the SEC's figures as filed hold
        in its place, as a decision reads them (REQ-LEAD-HIST-12,
        :mod:`stonks.store.statement_sources`). A filing counts from the day
        after it, like the vendor's. ``VENDOR_ROW`` is not true for a period
        only the SEC has."""
        from stonks.store.statement_sources import overlay_sec_figures, sec_figures_sql, us_listed

        names = [t for t in self.tickers if us_listed(t)]
        if not names or not self._holds_sec_figures:
            return rows
        known = "filing_date < $day AND known_at <= $day + INTERVAL 1 DAY"
        figures = self.lake.con.execute(
            sec_figures_sql(table, rows.columns, known=known),
            {"tickers": names, "day": self.as_of},
        ).df()
        merged, _ = overlay_sec_figures(rows, figures, with_sources=False)
        return merged

    @cached_property
    def _holds_sec_figures(self) -> bool:
        return (
            self.lake.con.execute("SELECT 1 FROM filed_fact_versions LIMIT 1").fetchone()
            is not None
        )

    @cached_property
    def income(self) -> pd.DataFrame:
        """Trailing-twelve-month ``revenue`` and ``net_income`` per ticker
        and the twelve months before (``revenue_prior``), from one query.
        Four quarters when the lake has them (all values present, spanning
        at most :data:`TTM_MAX_SPAN_DAYS`), else the latest annual
        statement and the one before it."""
        if not self.tickers:
            return pd.DataFrame()

        def four(col: str, first: int) -> str:
            rows = f"rn BETWEEN {first} AND {first + 3}"
            return (
                f"CASE WHEN count({col}) FILTER (WHERE {rows}) = 4"
                f" THEN sum({col}) FILTER (WHERE {rows}) END"
            )

        def whole(first: int) -> str:
            return (
                f"(count(*) FILTER (WHERE rn BETWEEN {first} AND {first + 3}) = 4"
                f" AND date_diff('day', max(period_end) FILTER (WHERE rn = {first + 3}),"
                f" max(period_end) FILTER (WHERE rn = {first})) <= {TTM_MAX_SPAN_DAYS})"
            )

        # The statement rows known on the date (P12: the version Stonks had
        # seen, from the day after filing), then one set-based query over them.
        known = self._income_known
        if known.empty:
            return pd.DataFrame()
        con = self.lake.con.cursor()
        try:
            with registered(con, "known_income", known):
                df = con.execute(
                    f"""WITH s AS (
                            SELECT ticker, period_end, frequency,
                                   {_nan_null("revenue")} AS revenue,
                                   {_nan_null("net_income")} AS net_income,
                                   row_number() OVER (
                                       PARTITION BY ticker, frequency ORDER BY period_end DESC) AS rn
                              FROM known_income
                        ),
                        q AS (
                            SELECT ticker, {whole(1)} AS now_ok, {whole(5)} AS prior_ok,
                                   {four("revenue", 1)} AS revenue,
                                   {four("net_income", 1)} AS net_income,
                                   {four("revenue", 5)} AS revenue_prior
                              FROM s WHERE frequency = 'Q' GROUP BY ticker
                        ),
                        a AS (
                            SELECT ticker,
                                   max(revenue) FILTER (WHERE rn = 1) AS revenue,
                                   max(net_income) FILTER (WHERE rn = 1) AS net_income,
                                   max(revenue) FILTER (WHERE rn = 2) AS revenue_prior
                              FROM s WHERE frequency = 'A' GROUP BY ticker
                        )
                        SELECT COALESCE(q.ticker, a.ticker) AS ticker,
                               CASE WHEN q.now_ok THEN q.revenue ELSE a.revenue END AS revenue,
                               CASE WHEN q.now_ok THEN q.net_income ELSE a.net_income END AS net_income,
                               CASE WHEN q.now_ok THEN (CASE WHEN q.prior_ok THEN q.revenue_prior END)
                                    ELSE a.revenue_prior END AS revenue_prior
                          FROM q FULL JOIN a ON a.ticker = q.ticker
                         WHERE COALESCE(q.now_ok, FALSE) OR a.ticker IS NOT NULL"""
                ).df()
        finally:
            con.close()
        return df.set_index("ticker") if not df.empty else pd.DataFrame()

    @cached_property
    def _income_known(self) -> pd.DataFrame:
        """Income statement rows known on the date (P12), newest first."""
        return self._statement("income_statement", ["revenue", "net_income", "currency"])

    @cached_property
    def income_currency(self) -> dict[str, str]:
        """``{ticker: currency}`` of the newest income statement known on
        the date: the currency its figures are reported in."""
        if not self.tickers:
            return {}
        return _currencies(self._income_known.groupby("ticker").head(1).set_index("ticker"))

    @cached_property
    def balance_currency(self) -> dict[str, str]:
        """``{ticker: currency}`` of the balance sheet :attr:`balance` uses."""
        return _currencies(self.balance) if self.tickers else {}

    @cached_property
    def _statement_fx(self) -> Any:
        from stonks.fx.rates import load_fx_rates

        wanted = {
            *self.currencies.values(),
            *self.income_currency.values(),
            *self.balance_currency.values(),
        }
        return load_fx_rates(self.lake, wanted, end=self.as_of)

    def in_quote_currency(
        self, values: dict[str, float], reported: dict[str, str]
    ) -> dict[str, float]:
        """Statement ``values`` reported in ``reported`` currencies, in each
        ticker's quote currency at the rate known on the date (P12), so a
        valuation ratio divides like by like. Minor units (``GBX``) scale
        first. A side with no stored currency is taken as it is. A ticker
        with no rate is left out and named in :attr:`fx_missing` (never
        guessed)."""
        out: dict[str, float] = {}
        for ticker, value in values.items():
            source, target = reported.get(ticker), self.currencies.get(ticker)
            if source is None or target is None:
                out[ticker] = value
                continue
            rate = self._statement_fx.rate(source, target, self.as_of)
            if rate is None:
                self.fx_missing.add(ticker)
                continue
            out[ticker] = value * rate
        return out

    @cached_property
    def balance(self) -> pd.DataFrame:
        """The latest balance sheet known on the date, per ticker, with
        ``total_debt``."""
        if not self.tickers:
            return pd.DataFrame()
        df = self._statement("balance_sheet", _BALANCE_COLS)
        latest = df.groupby("ticker").head(1).set_index("ticker")
        split = latest["long_term_debt"].fillna(0) + latest["short_term_debt"].fillna(0)
        has_split = latest["long_term_debt"].notna() | latest["short_term_debt"].notna()
        # The SEC data has no short term debt, so a balance only it holds
        # does not say what the whole debt is.
        has_split &= latest[VENDOR_ROW].eq(True) | latest["short_term_debt"].notna()
        latest["total_debt"] = latest["short_long_term_debt_total"].where(
            latest["short_long_term_debt_total"].notna(), split.where(has_split)
        )
        return latest

    def column(self, frame: pd.DataFrame, name: str) -> dict[str, float]:
        if frame.empty or name not in frame:
            return {}
        return finite(frame[name].to_dict())

    # ---- market cap and dividends --------------------------------------------------------

    @cached_property
    def market_cap(self) -> dict[str, float]:
        """The stored market cap of the last :data:`MARKET_CAP_MAX_AGE_DAYS`
        days, else the last close times the shares outstanding."""
        out: dict[str, float] = {}
        if self.tickers:
            rows = self.lake.con.execute(
                """SELECT ticker, arg_max(market_cap, date) FROM market_cap_history
                    WHERE ticker = ANY(?) AND date <= ? AND date >= ?
                    GROUP BY ticker""",
                [
                    self.tickers,
                    self.as_of,
                    self.as_of - timedelta(days=MARKET_CAP_MAX_AGE_DAYS),
                ],
            ).fetchall()
            out = finite(dict(rows))
        shares = self.column(self.balance, "common_stock_shares_outstanding")
        for ticker, price in self.last_close.items():
            if ticker not in out and ticker in shares:
                out[ticker] = price * shares[ticker]
        return out

    @cached_property
    def dividends_ttm(self) -> dict[str, float]:
        """Cash dividends with an ex date in the last year, per share of the
        day :attr:`last_close` is from: a payment before a split since then
        counts in the new shares, as the price does."""
        if not self.tickers:
            return {}
        span = [self.tickers, self.as_of, self.as_of - timedelta(days=365)]
        paid = self.lake.con.execute(
            """SELECT ticker, list((ex_date, amount) ORDER BY ex_date) FROM dividends
                WHERE ticker = ANY(?) AND ex_date <= ? AND ex_date > ?
                  AND amount IS NOT NULL
                GROUP BY ticker""",
            span,
        ).fetchall()
        splits = self.lake.con.execute(
            """SELECT ticker, date, ratio FROM stock_splits
                WHERE ticker = ANY(?) AND date <= ? AND date > ? AND ratio > 0""",
            span,
        ).fetchall()
        actions = CorporateActions.from_events(Split(*row) for row in splits)
        stats = self.price_stats
        priced: dict[Any, date] = {}
        if "last_bar" in stats:
            priced = pd.to_datetime(stats["last_bar"]).dropna().dt.date.to_dict()
        return finite(
            {
                ticker: split_adjusted_cash(
                    payments, ticker, actions, priced.get(ticker, self.as_of)
                )
                for ticker, payments in paid
            }
        )

    # ---- calendar events (REQ-UNIV-SCR-8) ------------------------------------------------

    @cached_property
    def days_to_earnings(self) -> dict[str, float]:
        """Calendar days to each ticker's next earnings report."""
        return self._days_to_event("earnings", "earnings_calendar_versions", "period_end")

    @cached_property
    def days_to_ex_dividend(self) -> dict[str, float]:
        """Calendar days to each ticker's next ex-dividend date."""
        return self._days_to_event("dividends", "dividend_calendar_versions", "ex_date")

    def _days_to_event(self, calendar: str, table: str, key: str) -> dict[str, float]:
        """Days from the date to the first event on or after it, as known by
        the end of it (P12): the newest version of each event seen by then,
        without the events its source had stopped listing by then."""
        if not self.tickers:
            return {}
        day = {"earnings": "report_date", "dividends": "ex_date"}[calendar]
        end = datetime.combine(self.as_of + timedelta(days=1), time())
        rows = self.lake.con.execute(
            f"""WITH known AS (
                    SELECT ticker, {key} AS event_key, {day} AS event_day
                      FROM {table}
                     WHERE ticker = ANY($tickers) AND known_at < $end
                   QUALIFY row_number() OVER (
                               PARTITION BY ticker, {key} ORDER BY known_at DESC) = 1
                )
                SELECT k.ticker, date_diff('day', CAST($day AS DATE), min(k.event_day))
                  FROM known k
                 WHERE k.event_day >= $day
                   AND NOT EXISTS (
                        SELECT 1 FROM calendar_withdrawals w
                         WHERE w.calendar = $calendar AND w.ticker = k.ticker
                           AND w.event_key = k.event_key AND w.withdrawn_at < $end
                           AND (w.relisted_at IS NULL OR w.relisted_at >= $end))
                 GROUP BY k.ticker""",
            {"tickers": self.tickers, "end": end, "day": self.as_of, "calendar": calendar},
        ).fetchall()
        return finite(dict(rows))
