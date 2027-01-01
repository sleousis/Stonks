"""Lake persistence for the event calendars (migration 020) and the news
reads the console shows (migration 002 tables ``news``, ``news_sentiment``).

Writes are idempotent upserts keyed as in the migration. Earnings and
dividend rows also keep every change in their ``_versions`` twin
(migration 038) with ``known_at``, the time Stonks first saw it, so a
backtest reads the calendar as it was known at its decision (P12,
REQ-UNIV-CAL-4). An event its source stopped listing (cancelled, or moved
past the days a refresh covers) is noted in ``calendar_withdrawals`` and no
read returns it until it is listed again (REQ-NOTIF-EVENT-5). Reads take a
date window and an optional ticker list; an empty list reads nothing (a scope
with no tickers has no events), ``None`` reads everything.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal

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
from stonks.logging import get_logger
from stonks.store.versions import record_current, upsert_versioned

if TYPE_CHECKING:  # pragma: no cover
    from stonks.store.lake import DuckDBLake

_log = get_logger("stonks.calendars.store")

#: A calendar whose events can be withdrawn: table, date column, key column.
WithdrawableCalendar = Literal["earnings", "dividends"]
_WITHDRAWABLE: dict[str, tuple[str, str, str]] = {
    "earnings": ("earnings_calendar", "report_date", "period_end"),
    "dividends": ("dividend_calendar", "ex_date", "ex_date"),
}
#: A refresh that lost more events than this, and more than this share of
#: them, is taken for a cut answer: nothing is withdrawn.
WITHDRAW_MAX_ROWS = 20
WITHDRAW_MAX_SHARE = 0.2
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


_NEWS_COLS = "n.ticker, n.published_at, n.title, n.url, n.source_name, n.sentiment, n.tags"
_NEWEST_PER_TICKER = (
    "row_number() OVER (PARTITION BY n.ticker ORDER BY n.published_at DESC, n.title)"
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


def _news_items(df: pd.DataFrame) -> list[NewsItem]:
    out = []
    for r in _records(df):
        r["tags"] = r["tags"] or []
        r["published_at"] = r["published_at"].replace(tzinfo=UTC)
        out.append(NewsItem(**r))
    return out


def _as_date(value: Any) -> date:
    return value.date() if isinstance(value, datetime) else value


def _ticker_clause(tickers: Sequence[str] | None, column: str) -> tuple[str, list[Any]]:
    if tickers is None:
        return "", []
    return f" AND {column} = ANY(?)", [list(tickers)]


def _listed_now(calendar: WithdrawableCalendar, alias: str) -> str:
    """SQL: the event in ``alias`` is still listed by its source."""
    key = _WITHDRAWABLE[calendar][2]
    return (
        f"NOT EXISTS (SELECT 1 FROM calendar_withdrawals w WHERE w.calendar = '{calendar}'"
        f" AND w.ticker = {alias}.ticker AND w.event_key = {alias}.{key}"
        " AND w.relisted_at IS NULL)"
    )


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
        # A NULL counts here: the row is the vendor's whole view of one report,
        # and a report that moved has no time of day yet. What it said before
        # stays in the versions.
        with self._lake.transaction():
            df = self._keep_date_status(df)
            count = upsert_versioned(
                self._lake, df, table="earnings_calendar", cols=_EARNINGS_COLS, pk=_EARNINGS_PK,
                known_at=stamp, unversioned=("updated_at",), nulls_overwrite=True,
            )  # fmt: skip
            self._relist(df, "earnings", stamp)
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
                "SELECT ticker, period_end, report_date FROM earnings_calendar e"
                f" WHERE report_date >= ? AND ticker = ANY(?) AND {_listed_now('earnings', 'e')}"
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
            record_current(
                self._lake, keys, current="earnings_calendar", versions="earnings_calendar_versions",
                cols=tuple(c for c in _EARNINGS_COLS if c != "updated_at"), pk=_EARNINGS_PK,
                known_at=stamp,
            )  # fmt: skip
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
            count = upsert_versioned(
                self._lake, df, table="dividend_calendar", cols=_DIVIDEND_COLS, pk=_DIVIDEND_PK,
                known_at=stamp, unversioned=("updated_at",),
            )  # fmt: skip
            self._relist(df, "dividends", stamp)
        return count

    def _relist(self, df: pd.DataFrame, calendar: WithdrawableCalendar, known_at: datetime) -> None:
        """Close the withdrawal of every event ``df`` lists again."""
        key = _WITHDRAWABLE[calendar][2]
        keys = pd.DataFrame(df[["ticker", key]]).drop_duplicates()
        with self._lake._registered(keys, "_cal_listed"):
            self._lake.con.execute(
                f"""UPDATE calendar_withdrawals AS w SET relisted_at = CAST(? AS TIMESTAMP)
                     WHERE w.calendar = ? AND w.relisted_at IS NULL
                       AND EXISTS (SELECT 1 FROM _cal_listed k
                                    WHERE k.ticker = w.ticker
                                      AND CAST(k.{key} AS DATE) = w.event_key)""",
                [known_at, calendar],
            )

    def withdraw_unlisted(
        self,
        calendar: WithdrawableCalendar,
        rows: Sequence[EarningsEventRow] | Sequence[DividendEventRow],
        start: date,
        end: date,
        *,
        source: str,
        known_at: datetime | None = None,
    ) -> int:
        """Note the future events of ``source`` dated ``start`` to ``end``
        that a whole-market answer ``rows`` over those days no longer lists.
        An empty answer, or one that lost far too many, withdraws nothing:
        a vendor outage is no cancellation. Returns how many were noted."""
        if not rows:
            return 0
        stamp = known_at or _now()
        table, day_col, key = _WITHDRAWABLE[calendar]
        listed = pd.DataFrame(
            [(r.ticker, getattr(r, key)) for r in rows], columns=["ticker", "event_key"]
        ).drop_duplicates()
        first = max(start, stamp.date())
        con = self._lake.con
        with self._lake.transaction(), self._lake._registered(listed, "_cal_listed"):
            found = con.execute(
                f"""SELECT t.ticker, t.{key},
                           EXISTS (SELECT 1 FROM _cal_listed k WHERE k.ticker = t.ticker
                                      AND CAST(k.event_key AS DATE) = t.{key}) AS still
                      FROM {table} t
                     WHERE t.source = ? AND t.{day_col} BETWEEN ? AND ?
                       AND {_listed_now(calendar, "t")}""",
                [source, first, end],
            ).fetchall()
            gone = [(t, k) for t, k, still in found if not still]
            if len(gone) > max(WITHDRAW_MAX_ROWS, WITHDRAW_MAX_SHARE * len(found)):
                _log.warning(
                    "calendars.answer_looks_cut",
                    calendar=calendar,
                    source=source,
                    missing=len(gone),
                    stored=len(found),
                )
                return 0
            for ticker, event_key in gone:
                con.execute(
                    "INSERT INTO calendar_withdrawals (calendar, ticker, event_key, withdrawn_at)"
                    " VALUES (?, ?, ?, CAST(? AS TIMESTAMP)) ON CONFLICT DO NOTHING",
                    [calendar, ticker, event_key, stamp],
                )
        if gone:
            _log.info("calendars.withdrawn", calendar=calendar, source=source, events=len(gone))
        return len(gone)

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
               AND {_listed_now("earnings", "e")}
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

    def moved_earnings(
        self, start: date, *, tickers: Sequence[str] | None = None
    ) -> list[dict[str, Any]]:
        """Reports dated ``start`` or later that once had another date, with
        those dates in ``earlier`` (:mod:`stonks.calendars.moved`)."""
        if tickers is not None and not tickers:
            return []
        clause, params = _ticker_clause(tickers, "e.ticker")
        rows = self._lake.con.execute(
            f"""
            SELECT e.ticker, any_value(i.name) AS name, e.period_end, e.report_date,
                   any_value(e.before_after_market) AS before_after_market,
                   list(DISTINCT v.report_date) AS earlier
              FROM earnings_calendar e
              JOIN earnings_calendar_versions v
                ON v.ticker = e.ticker AND v.period_end = e.period_end
               AND v.report_date <> e.report_date
              LEFT JOIN instruments i ON i.id = e.ticker
             WHERE e.report_date >= ?{clause}
               AND {_listed_now("earnings", "e")}
             GROUP BY e.ticker, e.period_end, e.report_date
             ORDER BY e.report_date, e.ticker
            """,
            [start, *params],
        ).fetchall()
        names = ("ticker", "name", "period_end", "report_date", "before_after_market", "earlier")
        return [dict(zip(names, r, strict=True)) for r in rows]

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
               AND {_listed_now("dividends", "c")}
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
        self,
        tickers: Sequence[str],
        *,
        limit: int,
        since: date | None = None,
        per_ticker: int | None = None,
    ) -> list[NewsItem]:
        """The newest articles on ``tickers`` first. With ``per_ticker`` each
        ticker gives at most that many, so a busy one leaves room."""
        if not tickers:
            return []
        params: list[Any] = [list(tickers)]
        clause = ""
        if since is not None:
            clause = " AND published_at >= ?"
            params.append(datetime.combine(since, datetime.min.time()))
        seats = ""
        if per_ticker is not None:
            seats = f"QUALIFY {_NEWEST_PER_TICKER} <= ?"
            params.append(per_ticker)
        df = self._lake.sql(
            f"""
            SELECT {_NEWS_COLS}
              FROM news n
             WHERE ticker = ANY(?){clause}
             {seats}
             ORDER BY published_at DESC, ticker, title
             LIMIT ?
            """,
            [*params, limit],
        )
        return _news_items(df)

    def news_in(
        self, windows: Mapping[str, tuple[datetime, datetime]], *, per_ticker: int
    ) -> list[NewsItem]:
        """The newest articles of each ticker inside its own window: after
        the first moment (aware), up to and with the second one."""
        if not windows:
            return []
        naive = [
            tuple(at.astimezone(UTC).replace(tzinfo=None) for at in window)
            for window in windows.values()
        ]
        df = self._lake.sql(
            f"""
            SELECT {_NEWS_COLS}
              FROM news n
              JOIN (SELECT unnest(?) AS key, unnest(?) AS after, unnest(?) AS until) w
                ON n.ticker = w.key AND n.published_at > w.after AND n.published_at <= w.until
             WHERE n.ticker = ANY(?)
             QUALIFY {_NEWEST_PER_TICKER} <= ?
             ORDER BY published_at DESC, ticker, title
            """,
            [
                list(windows),
                [after for after, _ in naive],
                [until for _, until in naive],
                list(windows),
                per_ticker,
            ],
        )
        return _news_items(df)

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
