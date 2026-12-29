"""Lake persistence for the event calendars (migration 020) and the news
reads the console shows (migration 002 tables ``news``, ``news_sentiment``).

Writes are idempotent upserts keyed as in the migration. Earnings and
dividend rows also keep every change in their ``_versions`` twin
(migration 038) with ``known_at``, the time Stonks first saw it, so a
backtest reads the calendar as it was known at its decision (P12,
REQ-UNIV-CAL-4). Reads take a date
window and an optional ticker list; an empty list reads nothing (a scope
with no tickers has no events), ``None`` reads everything.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any

import pandas as pd

from stonks.calendars.importance import ImportanceRater, default_rater
from stonks.calendars.models import (
    DividendEvent,
    EarningsEvent,
    EconomicEvent,
    FilingEvent,
    NewsItem,
    SentimentDay,
)
from stonks.ingest.calendar_schemas import (
    DateStatus,
    DividendEventRow,
    EarningsDateRow,
    EarningsEventRow,
    EconomicEventRow,
)

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

#: Two sources mean the same report when their days are at most this far
#: apart. Reports of one company are about 90 days apart.
SAME_REPORT_DAYS = 30

_EARNINGS_COLS = (
    "ticker",
    "period_end",
    "report_date",
    "before_after_market",
    "date_status",
    "currency",
    "eps_estimate",
    "eps_actual",
    "eps_difference",
    "surprise_percent",
    "source",
    "updated_at",
)
_EARNINGS_PK = ("ticker", "period_end")
_DIVIDEND_PK = ("ticker", "ex_date")
_DIVIDEND_COLS = (
    "ticker",
    "ex_date",
    "amount",
    "currency",
    "record_date",
    "pay_date",
    "declaration_date",
    "source",
    "updated_at",
)
_ECONOMIC_COLS = (
    "country",
    "event_time",
    "event_type",
    "comparison",
    "period",
    "actual",
    "previous",
    "estimate",
    "change",
    "change_pct",
    "source",
    "updated_at",
)


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def _frame(
    rows: Iterable[Any], source: str, cols: tuple[str, ...], stamp: datetime | None = None
) -> pd.DataFrame:
    stamp = stamp or _now()
    records = [{**row.model_dump(), "source": source, "updated_at": stamp} for row in rows]
    return pd.DataFrame(records, columns=list(cols))


def _clean(value: Any) -> Any:
    """``None`` for pandas NA/NaN/NaT, python dates and datetimes otherwise."""
    if value is None:
        return None
    if isinstance(value, list | tuple):
        return list(value)
    if hasattr(value, "tolist") and not isinstance(value, str):
        # numpy arrays (VARCHAR[] columns)
        try:
            return list(value.tolist())
        except TypeError:
            pass
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.to_pydatetime()
    return value


def _records(df: pd.DataFrame) -> list[dict[str, Any]]:
    return [{k: _clean(v) for k, v in r.items()} for r in df.to_dict(orient="records")]


def _as_date(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value


def _ticker_clause(tickers: Sequence[str] | None, column: str) -> tuple[str, list[Any]]:
    if tickers is None:
        return "", []
    return f" AND {column} = ANY(?)", [list(tickers)]


class CalendarStore:
    """Reads and writes the calendars on an open lake."""

    def __init__(self, lake: DuckDBLake, *, rater: ImportanceRater | None = None) -> None:
        self._lake = lake
        self._rater = rater or default_rater()

    # ---- writes ----------------------------------------------------------------

    def upsert_earnings(
        self,
        rows: Iterable[EarningsEventRow],
        *,
        source: str,
        known_at: datetime | None = None,
    ) -> int:
        """Last write wins per ``(ticker, period_end)``: a moved report
        date replaces the old one, and the change is kept as a version
        stamped ``known_at`` (default now, naive UTC). A row that does not
        say whether its date is confirmed keeps the stored answer while the
        date stays the same."""
        stamp = known_at or _now()
        df = _frame(rows, source, _EARNINGS_COLS, stamp)
        if df.empty:
            return 0
        with self._lake.transaction():
            df = self._keep_date_status(df)
            count = self._lake._upsert(
                df, table="earnings_calendar", cols=_EARNINGS_COLS, pk=_EARNINGS_PK
            )
            self._record_versions(df, "earnings_calendar", _EARNINGS_COLS, _EARNINGS_PK, stamp)
        return count

    def _keep_date_status(self, df: pd.DataFrame) -> pd.DataFrame:
        silent = sorted({r["ticker"] for r in _records(df) if r["date_status"] is None})
        if not silent:
            return df
        stored = self._lake.sql(
            "SELECT ticker, period_end, report_date, date_status FROM earnings_calendar"
            " WHERE date_status IS NOT NULL AND ticker = ANY(?)",
            [silent],
        )
        known = {
            (r["ticker"], _as_date(r["period_end"]), _as_date(r["report_date"])): r["date_status"]
            for r in _records(stored)
        }
        if not known:
            return df
        keys = zip(df["ticker"], df["period_end"], df["report_date"], strict=True)
        kept = [
            status if isinstance(status, str) else known.get((t, _as_date(p), _as_date(d)))
            for status, (t, p, d) in zip(df["date_status"], keys, strict=True)
        ]
        return df.assign(date_status=pd.Series(kept, index=df.index, dtype=object))

    def mark_date_status(
        self, rows: Iterable[EarningsDateRow], today: date, *, known_at: datetime | None = None
    ) -> int:
        """Say on each company's next stored report (from ``today`` on)
        whether its date is confirmed (REQ-UNIV-CAL-5). ``estimated`` holds
        for the same report (:data:`SAME_REPORT_DAYS`) whatever day the row
        names. ``confirmed`` counts only for the stored day, and an older
        answer it contradicts is cleared. The date itself never changes.
        Returns how many reports got an answer."""
        said = {r.ticker: r for r in rows if r.date_status is not None}
        if not said:
            return 0
        stamp = known_at or _now()
        with self._lake.transaction():
            stored = self._lake.sql(
                "SELECT ticker, period_end, report_date FROM earnings_calendar"
                " WHERE report_date >= ? AND ticker = ANY(?)"
                " QUALIFY row_number() OVER (PARTITION BY ticker ORDER BY report_date) = 1",
                [today, sorted(said)],
            )
            changed = []
            marked = 0
            for r in _records(stored):
                row = said[r["ticker"]]
                apart = abs((row.report_date - _as_date(r["report_date"])).days)
                if apart > SAME_REPORT_DAYS:
                    continue  # it speaks of another quarter
                same = row.date_status == "estimated" or apart == 0
                status: DateStatus | None = row.date_status if same else None
                marked += status is not None
                changed.append(
                    {
                        "ticker": r["ticker"],
                        "period_end": _as_date(r["period_end"]),
                        "status": status,
                    }
                )
            if not changed:
                return 0
            for item in changed:
                self._lake.con.execute(
                    "UPDATE earnings_calendar SET date_status = ?, updated_at = ?"
                    " WHERE ticker = ? AND period_end = ? AND date_status IS DISTINCT FROM ?",
                    [item["status"], stamp, item["ticker"], item["period_end"], item["status"]],
                )
            keys = pd.DataFrame(changed, columns=pd.Index(_EARNINGS_PK))
            self._record_versions(keys, "earnings_calendar", _EARNINGS_COLS, _EARNINGS_PK, stamp)
        return marked

    def upsert_dividends(
        self,
        rows: Iterable[DividendEventRow],
        *,
        source: str,
        known_at: datetime | None = None,
    ) -> int:
        """Per ``(ticker, ex_date)``. A NULL never overwrites a stored value:
        one vendor lists only the date, another the amount. The merged row
        is kept as a version when it changed."""
        stamp = known_at or _now()
        df = _frame(rows, source, _DIVIDEND_COLS, stamp)
        if df.empty:
            return 0
        with self._lake.transaction():
            count = self._lake._upsert_preserve_nulls(
                df, table="dividend_calendar", cols=_DIVIDEND_COLS, pk=_DIVIDEND_PK
            )
            self._record_versions(df, "dividend_calendar", _DIVIDEND_COLS, _DIVIDEND_PK, stamp)
        return count

    def _record_versions(
        self,
        df: pd.DataFrame,
        table: str,
        cols: tuple[str, ...],
        pk: tuple[str, ...],
        known_at: datetime,
    ) -> None:
        """Append the stored row of each upserted key to ``<table>_versions``
        unless it equals that key's newest version. ``updated_at`` is not
        part of a version: rewriting the same values adds none."""
        values = tuple(c for c in cols if c != "updated_at")
        keys = pd.DataFrame(df[list(pk)]).drop_duplicates()
        key_match = " AND ".join(f"k.{c} = t.{c}" for c in pk)
        same_key = " AND ".join(f"l.{c} = t.{c}" for c in pk)
        unchanged = " AND ".join(f"l.{c} IS NOT DISTINCT FROM t.{c}" for c in values)
        lake = self._lake
        with lake._registered(keys, "_cal_keys"):
            lake.con.execute(
                f"""
                INSERT INTO {table}_versions ({", ".join(values)}, known_at)
                SELECT {", ".join(f"t.{c}" for c in values)}, CAST(? AS TIMESTAMP)
                  FROM {table} t
                 WHERE EXISTS (SELECT 1 FROM _cal_keys k WHERE {key_match})
                   AND NOT EXISTS (
                        SELECT 1 FROM (
                            SELECT v.*, row_number() OVER (
                                       PARTITION BY {", ".join(f"v.{c}" for c in pk)}
                                       ORDER BY v.known_at DESC) AS rn
                              FROM {table}_versions v
                             WHERE v.ticker IN (SELECT DISTINCT ticker FROM _cal_keys)
                        ) l
                         WHERE l.rn = 1 AND {same_key} AND {unchanged})
                ON CONFLICT DO NOTHING
                """,
                [known_at],
            )

    def upsert_economic(self, rows: Iterable[EconomicEventRow], *, source: str) -> int:
        df = _frame(rows, source, _ECONOMIC_COLS)
        if not df.empty:
            # naive UTC in the lake, like every other timestamp
            df["event_time"] = pd.to_datetime(df["event_time"], utc=True).dt.tz_localize(None)
        return self._lake._upsert(
            df,
            table="economic_events",
            cols=_ECONOMIC_COLS,
            pk=("country", "event_time", "event_type", "comparison"),
        )

    # ---- reads -----------------------------------------------------------------

    def earnings(
        self, start: date, end: date, *, tickers: Sequence[str] | None = None
    ) -> list[EarningsEvent]:
        """Reports with ``start <= report_date <= end``, by date then ticker."""
        if tickers is not None and not tickers:
            return []
        clause, params = _ticker_clause(tickers, "e.ticker")
        df = self._lake.sql(
            f"""
            SELECT e.ticker, i.name, e.period_end, e.report_date, e.before_after_market,
                   e.date_status, e.currency, e.eps_estimate, e.eps_actual, e.eps_difference,
                   e.surprise_percent
              FROM earnings_calendar e LEFT JOIN instruments i ON i.id = e.ticker
             WHERE e.report_date BETWEEN ? AND ?{clause}
             ORDER BY e.report_date, e.ticker
            """,
            [start, end, *params],
        )
        out = []
        for r in _records(df):
            r["period_end"] = _as_date(r["period_end"])
            r["report_date"] = _as_date(r["report_date"])
            out.append(EarningsEvent(**r))
        return out

    def filings(
        self, start: date, end: date, *, tickers: Sequence[str] | None = None
    ) -> list[FilingEvent]:
        """Current reports (8-K) accepted from ``start`` to ``end`` (UTC days),
        oldest first, with each item's meaning (roadmap 23.13)."""
        from stonks.ingest.filing_schemas import CURRENT_REPORT_ITEMS

        if tickers is not None and not tickers:
            return []
        clause, params = _ticker_clause(tickers, "f.ticker")
        df = self._lake.sql(
            f"""
            SELECT f.ticker, i.name, f.form, f.known_at AS accepted_at, f.items, f.url
              FROM corporate_filings f LEFT JOIN instruments i ON i.id = f.ticker
             WHERE f.form IN ('8-K', '8-K/A')
               AND CAST(f.known_at AS DATE) BETWEEN ? AND ?{clause}
             ORDER BY f.known_at, f.ticker
            """,
            [start, end, *params],
        )
        out = []
        for r in _records(df):
            items = [c for c in str(r.pop("items") or "").split(",") if c]
            r["accepted_at"] = pd.Timestamp(r["accepted_at"]).to_pydatetime()
            names = [CURRENT_REPORT_ITEMS.get(c, "item " + c) for c in items]
            out.append(FilingEvent(**r, items=items, item_names=names))
        return out

    def dividends(
        self, start: date, end: date, *, tickers: Sequence[str] | None = None
    ) -> list[DividendEvent]:
        """Ex-dividend dates in the window. A calendar row without an amount
        takes it (and the other dates) from ``dividends`` when that table
        has the same ex-date."""
        if tickers is not None and not tickers:
            return []
        clause, params = _ticker_clause(tickers, "c.ticker")
        df = self._lake.sql(
            f"""
            SELECT c.ticker, i.name, c.ex_date,
                   COALESCE(c.amount, d.amount) AS amount,
                   COALESCE(c.currency, d.currency) AS currency,
                   COALESCE(c.record_date, d.record_date) AS record_date,
                   COALESCE(c.pay_date, d.pay_date) AS pay_date,
                   COALESCE(c.declaration_date, d.declaration_date) AS declaration_date
              FROM dividend_calendar c
              LEFT JOIN dividends d ON d.ticker = c.ticker AND d.ex_date = c.ex_date
              LEFT JOIN instruments i ON i.id = c.ticker
             WHERE c.ex_date BETWEEN ? AND ?{clause}
             ORDER BY c.ex_date, c.ticker
            """,
            [start, end, *params],
        )
        out = []
        for r in _records(df):
            for key in ("ex_date", "record_date", "pay_date", "declaration_date"):
                if r[key] is not None:
                    r[key] = _as_date(r[key])
            out.append(DividendEvent(**r))
        return out

    def economic(
        self, start: date, end: date, *, countries: Sequence[str] | None = None
    ) -> list[EconomicEvent]:
        """Releases on the UTC days ``start`` to ``end``, in time order."""
        clause = ""
        params: list[Any] = [
            datetime.combine(start, datetime.min.time()),
            datetime.combine(end + timedelta(days=1), datetime.min.time()),
        ]
        if countries is not None:
            clause = " AND country = ANY(?)"
            params.append([c.upper() for c in countries])
        df = self._lake.sql(
            f"""
            SELECT country, event_time, event_type, comparison, period, actual, previous,
                   estimate, change, change_pct
              FROM economic_events
             WHERE event_time >= ? AND event_time < ?{clause}
             ORDER BY event_time, country, event_type, comparison
            """,
            params,
        )
        out = []
        for r in _records(df):
            r["event_time"] = r["event_time"].replace(tzinfo=UTC)
            out.append(EconomicEvent(**r, importance=self._rater.rate(r["event_type"])))
        return out

    def news(
        self, tickers: Sequence[str], *, limit: int, since: date | None = None
    ) -> list[NewsItem]:
        """The newest articles on ``tickers`` first."""
        if not tickers:
            return []
        params: list[Any] = [list(tickers)]
        clause = ""
        if since is not None:
            clause = " AND published_at >= ?"
            params.append(datetime.combine(since, datetime.min.time()))
        df = self._lake.sql(
            f"""
            SELECT ticker, published_at, title, url, source_name, sentiment, tags
              FROM news
             WHERE ticker = ANY(?){clause}
             ORDER BY published_at DESC, ticker, title
             LIMIT ?
            """,
            [*params, limit],
        )
        out = []
        for r in _records(df):
            r["tags"] = r["tags"] or []
            r["published_at"] = r["published_at"].replace(tzinfo=UTC)
            out.append(NewsItem(**r))
        return out

    def sentiment(self, tickers: Sequence[str], *, since: date) -> list[SentimentDay]:
        """Daily sentiment of ``tickers`` from ``since``, oldest first."""
        if not tickers:
            return []
        df = self._lake.sql(
            """
            SELECT ticker, date AS day, sentiment, article_count
              FROM news_sentiment
             WHERE ticker = ANY(?) AND date >= ?
             ORDER BY date, ticker
            """,
            [list(tickers), since],
        )
        out = []
        for r in _records(df):
            r["day"] = _as_date(r["day"])
            out.append(SentimentDay(**r))
        return out
