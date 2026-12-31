"""CompanyService: a company's stored accounts, insider trades, analyst
views and largest holders (REQ-UNIV-MKT-14).

Each answer carries its dates and its source. Asked for a past day, it says
what was known on that day (P12), read through the same
:class:`~stonks.store.pit.PointInTimeLake` a strategy reads: a restatement
seen later, a report filed later or a holder's report not yet public is not
in it. Asked for no day, it gives everything the lake holds now.

An answer with nothing in it says why (``missing``): nothing stored, not
known on that day, or a coin or commodity that files no accounts. A failed
read is an error, never an empty answer.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Literal, cast

import pandas as pd
from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.app.errors import FieldError, NotFoundError
from stonks.app.serialize import UtcDatetime
from stonks.auth.policy import Permission, require
from stonks.auth.principal import Principal
from stonks.core.clock import SYSTEM_CLOCK
from stonks.store.evidence import EvidenceGrade
from stonks.store.pit import PointInTimeLake

StatementKind = Literal["income_statement", "balance_sheet", "cash_flow_statement"]
Frequency = Literal["A", "Q"]
HolderKind = Literal["institution", "fund"]
Missing = Literal["not_stored", "not_known_then", "not_a_company"]
TradeKind = Literal[
    "purchase", "sale", "award", "option_exercise", "tax_payment", "gift", "return", "other"
]
PeriodRelative = Literal[
    "prior_year", "prior_quarter", "current_quarter", "next_quarter", "current_year", "next_year"
]

#: The lines a person looks for first, in the order a statement prints them.
MAIN_LINES: dict[StatementKind, tuple[str, ...]] = {
    "income_statement": (
        "revenue",
        "gross_profit",
        "operating_income",
        "ebitda",
        "interest_expense",
        "income_tax_expense",
        "net_income",
    ),
    "balance_sheet": (
        "cash_and_short_term_investments",
        "current_assets",
        "total_assets",
        "current_liabilities",
        "long_term_debt",
        "total_liabilities",
        "total_stockholder_equity",
        "common_stock_shares_outstanding",
    ),
    "cash_flow_statement": (
        "operating_cash_flow",
        "capital_expenditures",
        "free_cash_flow",
        "investing_cash_flow",
        "financing_cash_flow",
        "dividends_paid",
        "sale_purchase_of_stock",
    ),
}
#: Statement columns that name the period and hold no figure.
_PERIOD_COLUMNS = frozenset({"ticker", "period_end", "frequency", "filing_date", "currency"})

#: No figure is older. A half-typed year (0002) is refused, not computed on.
FIRST_DAY = date(1900, 1, 1)
DEFAULT_PERIODS = 4
MAX_PERIODS = 40
DEFAULT_ROWS = 20
MAX_ROWS = 100
#: The insider summary looks back this far.
RECENT_DAYS = 90
#: Ratings kept: the newest and the changes before it.
MAX_RATINGS = 6
#: An estimate shows until this long after its period ended.
ESTIMATE_KEPT_DAYS = 100
#: A holder whose last report ended this long before the newest one has most
#: likely left the list, so it is not shown.
HOLDER_STALE_DAYS = 200

#: What the code on an insider report means.
_TRADE_KINDS: dict[str, TradeKind] = {
    "P": "purchase",
    "S": "sale",
    "A": "award",
    "M": "option_exercise",
    "X": "option_exercise",
    "F": "tax_payment",
    "G": "gift",
    "D": "return",
}


class CompanyAnswer(BaseModel):
    """What every answer about a company says."""

    ticker: str
    #: The day the answer is for.
    as_of: date
    #: Why there is nothing in it, or null.
    missing: Missing | None = None
    #: One plain sentence on what is missing or how to read the dates.
    note: str | None = None


class FigureSource(BaseModel):
    """Where some lines of a statement came from."""

    #: ``sec``: the company's own filing. ``vendor``: the data provider.
    source: Literal["sec", "vendor"]
    accession_number: str | None = None
    #: Null when the source gave none: the day it was public is then assumed.
    filing_date: date | None = None
    #: ``as_filed`` and ``seen_live`` are the figures of the filing day.
    #: ``loaded_later`` may hold corrections made after it.
    evidence: EvidenceGrade | None = None
    lines: list[str]


class StatementPeriod(BaseModel):
    period_end: date
    frequency: Frequency
    filing_date: date | None = None
    #: The currency of every amount in ``values``. Share counts have none.
    currency: str | None = None
    #: Line item to figure, only the lines the statement has.
    values: dict[str, float]
    sources: list[FigureSource]
    #: The checks of the statement audit this period fails: read its figures
    #: with care. From the latest audit, also when a past day is asked for.
    failed_checks: list[str] = []


class CompanyStatements(CompanyAnswer):
    statement: StatementKind
    frequency: Frequency
    #: Newest first.
    periods: list[StatementPeriod] = []


class InsiderTrade(BaseModel):
    transaction_date: date
    #: The day it was reported, null when the source gave none.
    filing_date: date | None = None
    owner_name: str | None = None
    owner_relation: str | None = None
    owner_title: str | None = None
    #: ``purchase`` and ``sale`` are trades in the market. The rest are not a
    #: choice to buy or sell at that price.
    kind: TradeKind
    #: The code on the report.
    code: str | None = None
    shares: float | None = None
    price: float | None = None
    value: float | None = None
    currency: str | None = None
    shares_after: float | None = None
    url: str | None = None


class InsiderSummary(BaseModel):
    """Market purchases and sales over the last ``days`` days, by trade day."""

    days: int = RECENT_DAYS
    purchases: int = 0
    #: Null when a purchase has no value: part of a sum is not the sum.
    purchased_value: float | None = 0.0
    sales: int = 0
    sold_value: float | None = 0.0
    currency: str | None = None


class CompanyInsiders(CompanyAnswer):
    recent: InsiderSummary = InsiderSummary()
    #: Newest trade first, at most the number asked for.
    trades: list[InsiderTrade] = []
    #: How many are known in all.
    total: int = 0


class AnalystRatings(BaseModel):
    #: The day Stonks first saw these ratings.
    seen_on: date
    target_price: float | None = None
    strong_buy: int = 0
    buy: int = 0
    hold: int = 0
    sell: int = 0
    strong_sell: int = 0


class AnalystEstimate(BaseModel):
    period_end: date
    #: The period as it stood when the estimate was seen.
    period: PeriodRelative
    #: When Stonks first saw it, null when nobody recorded that.
    seen_at: UtcDatetime | None = None
    eps_avg: float | None = None
    eps_low: float | None = None
    eps_high: float | None = None
    eps_analysts: int | None = None
    revenue_avg: float | None = None
    revenue_low: float | None = None
    revenue_high: float | None = None
    revenue_analysts: int | None = None


class CompanyAnalysts(CompanyAnswer):
    #: The currency the shares trade in, for the price targets. The provider
    #: does not name the currency of its estimates.
    currency: str | None = None
    #: Newest first: the ratings now, then those before each change.
    ratings: list[AnalystRatings] = []
    #: Nearest period first.
    estimates: list[AnalystEstimate] = []


class CompanyHolder(BaseModel):
    name: str
    kind: HolderKind
    #: The end of the period the holder reported.
    report_date: date
    #: Percent of the company's shares, 7.5 for 7.5 percent.
    shares_pct: float | None = None
    shares: float | None = None
    change_shares: float | None = None
    change_pct: float | None = None


class CompanyHolders(CompanyAnswer):
    #: Largest first. Reports end on different days.
    holders: list[CompanyHolder] = []
    total: int = 0


def _utcnow() -> datetime:
    return SYSTEM_CLOCK.now()


class _Reader:
    """One company on one day: the lake as known then, or all of it now."""

    def __init__(self, lake: Any, ticker: str, today: date, as_of: date | None) -> None:
        found = lake.sql(
            "SELECT asset_class, currency FROM instruments WHERE id = ?", [ticker]
        ).to_dict(orient="records")
        if not found:
            raise NotFoundError(f"no instrument {ticker!r}")
        self.asset_class = found[0]["asset_class"]
        self.currency = _text(found[0]["currency"])
        self.lake = lake
        self.ticker = ticker
        self.day = as_of or today
        #: A past day is read as known then. Today is everything stored: all
        #: of it is known.
        self.past = self.day < today
        self.known = PointInTimeLake(lake, self.day if self.past else today + timedelta(days=1))

    def rows(self, method: str) -> pd.DataFrame:
        return getattr(self.known if self.past else self.lake, method)(self.ticker)

    def nothing(self, what: str, stored: bool) -> dict[str, Any]:
        """``missing`` and ``note`` of an answer without rows."""
        if self.past and stored:
            return {
                "missing": "not_known_then",
                "note": f"No {what} of {self.ticker} was known on {self.day}."
                " Stonks holds later ones.",
            }
        if self.asset_class != "equity":
            return {
                "missing": "not_a_company",
                "note": f"{self.ticker} is not a company, so it has no {what}.",
            }
        return {"missing": "not_stored", "note": f"Stonks holds no {what} for {self.ticker}."}


class CompanyService:
    def __init__(self, context: AppContext, *, clock: Callable[[], datetime] = _utcnow) -> None:
        self._ctx = context
        self._clock = clock

    def statements(
        self,
        principal: Principal,
        ticker: str,
        *,
        statement: StatementKind = "income_statement",
        frequency: Frequency = "A",
        lines: Literal["main", "all"] = "main",
        limit: int = DEFAULT_PERIODS,
        as_of: date | None = None,
    ) -> CompanyStatements:
        """One financial statement, newest period first."""
        today = self._day(principal, as_of)
        with self._ctx.lake() as lake:
            read = _Reader(lake, ticker, today, as_of)
            lag = 90 if read.past else 0
            rows, sources = read.known.statement_with_sources(
                statement, ticker, missing_filing_lag_days=lag
            )
            out = CompanyStatements(
                ticker=ticker, as_of=read.day, statement=statement, frequency=frequency
            )
            rows = rows.loc[(rows["frequency"] == frequency).to_numpy()].head(limit)
            if rows.empty:
                stored = lake.get_statement_history(statement, ticker)
                known_later = bool((stored["frequency"] == frequency).any())
                return out.model_copy(update=read.nothing("accounts of this kind", known_later))
            flags = lake.get_statement_flags(ticker, severity="error")
        wanted = (
            MAIN_LINES[statement]
            if lines == "main"
            else tuple(c for c in rows.columns if c not in _PERIOD_COLUMNS)
        )
        out.periods = [
            _period(row, wanted, sources, flags) for row in rows.to_dict(orient="records")
        ]
        return out

    def insiders(
        self,
        principal: Principal,
        ticker: str,
        *,
        limit: int = DEFAULT_ROWS,
        as_of: date | None = None,
    ) -> CompanyInsiders:
        """What the company's own people bought and sold, newest first."""
        today = self._day(principal, as_of)
        with self._ctx.lake() as lake:
            read = _Reader(lake, ticker, today, as_of)
            rows = read.rows("get_insider_transactions")
            out = CompanyInsiders(ticker=ticker, as_of=read.day)
            if rows.empty:
                stored = not lake.get_insider_transactions(ticker).empty
                return out.model_copy(update=read.nothing("insider trades", stored))
        trades = [_trade(r, read.currency) for r in rows.iloc[::-1].to_dict(orient="records")]
        out.trades, out.total = trades[:limit], len(trades)
        out.recent = _recent(trades, read.day, read.currency)
        return out

    def analysts(
        self, principal: Principal, ticker: str, *, as_of: date | None = None
    ) -> CompanyAnalysts:
        """Analyst ratings, price target and estimates as Stonks saw them."""
        today = self._day(principal, as_of)
        with self._ctx.lake() as lake:
            read = _Reader(lake, ticker, today, as_of)
            ratings = _ratings(read.rows("get_analyst_ratings"))
            forecasts = (
                read.known.get_analyst_forecasts(ticker, keep_known_at=True)
                if read.past
                else lake.get_current_analyst_forecasts(ticker)
            )
            out = CompanyAnalysts(
                ticker=ticker,
                as_of=read.day,
                currency=read.currency,
                ratings=ratings[:MAX_RATINGS],
                estimates=_estimates(forecasts, read.day),
            )
            if not out.ratings and not out.estimates:
                stored = bool(_ratings(lake.get_analyst_ratings(ticker))) or bool(
                    _estimates(lake.get_current_analyst_forecasts(ticker), read.day)
                )
                return out.model_copy(update=read.nothing("analyst views", stored))
        return out

    def holders(
        self,
        principal: Principal,
        ticker: str,
        *,
        kind: HolderKind | None = None,
        limit: int = DEFAULT_ROWS,
        as_of: date | None = None,
    ) -> CompanyHolders:
        """The largest institutions and funds that hold the shares."""
        today = self._day(principal, as_of)
        with self._ctx.lake() as lake:
            read = _Reader(lake, ticker, today, as_of)
            holders = _holders(read.rows("get_institutional_holders"), kind)
            out = CompanyHolders(ticker=ticker, as_of=read.day, total=len(holders))
            if not holders:
                stored = bool(_holders(lake.get_institutional_holders(ticker), kind))
                return out.model_copy(update=read.nothing("holders", stored))
        out.holders = holders[:limit]
        if read.past:
            out.note = (
                "Counted from when such reports are due: 45 days after the period for"
                " institutions, 60 for funds. The day each one was public is not stored."
            )
        return out

    def _day(self, principal: Principal, as_of: date | None) -> date:
        require(principal, Permission.READ)
        today = self._clock().date()
        if as_of is not None and as_of > today:
            raise FieldError("as_of", "invalid", "Pick today or a day before it.")
        if as_of is not None and as_of < FIRST_DAY:
            raise FieldError("as_of", "invalid", "Pick a day from 1900 on.")
        return today


def _period(
    row: dict[Any, Any], wanted: Sequence[str], sources: pd.DataFrame, flags: pd.DataFrame
) -> StatementPeriod:
    end, frequency = _date(row["period_end"]), str(row["frequency"])
    values = {c: v for c in wanted if (v := _number(row.get(c))) is not None}
    return StatementPeriod(
        period_end=cast(date, end),
        frequency=cast(Frequency, frequency),
        filing_date=_date(row.get("filing_date")),
        currency=_text(row.get("currency")),
        values=values,
        sources=_sources(_of_period(sources, end, frequency), values),
        failed_checks=[str(c) for c in _of_period(flags, end, frequency)["check_id"]],
    )


def _of_period(frame: pd.DataFrame, end: date | None, frequency: str) -> pd.DataFrame:
    ends = pd.to_datetime(frame["period_end"]) == pd.Timestamp(cast(date, end))
    return pd.DataFrame(frame.loc[(ends & (frame["frequency"] == frequency)).to_numpy()])


def _sources(cells: pd.DataFrame, values: dict[str, float]) -> list[FigureSource]:
    """The shown lines grouped by where they came from, in statement order."""
    by_line = {str(c["line_item"]): c for c in cells.to_dict(orient="records")}
    out: dict[tuple[Any, ...], FigureSource] = {}
    for line in values:
        cell = by_line[line]
        source = FigureSource(
            source=cell["source"],
            accession_number=_text(cell["accession_number"]),
            filing_date=_date(cell["filing_date"]),
            evidence=cast(EvidenceGrade | None, _text(cell["grade"])),
            lines=[],
        )
        key = (source.source, source.accession_number, source.filing_date, source.evidence)
        out.setdefault(key, source).lines.append(line)
    return list(out.values())


def _trade(row: dict[Any, Any], currency: str | None) -> InsiderTrade:
    code = _text(row["transaction_code"])
    url = _text(row["sec_link"])
    return InsiderTrade(
        transaction_date=cast(date, _date(row["transaction_date"])),
        filing_date=_date(row["filing_date"]),
        owner_name=_text(row["owner_name"]),
        owner_relation=_text(row["owner_relation"]),
        owner_title=_text(row["owner_title"]),
        kind=_TRADE_KINDS.get((code or "").upper(), "other"),
        code=code,
        shares=_number(row["shares"]),
        price=_number(row["price"]),
        value=_number(row["value"]),
        currency=currency,
        shares_after=_number(row["post_transaction_amount"]),
        # only web links, never javascript: or file:
        url=url if url and url.lower().startswith(("http://", "https://")) else None,
    )


def _recent(trades: list[InsiderTrade], day: date, currency: str | None) -> InsiderSummary:
    since = day - timedelta(days=RECENT_DAYS)
    recent = [t for t in trades if since < t.transaction_date <= day]
    bought = [t.value for t in recent if t.kind == "purchase"]
    sold = [t.value for t in recent if t.kind == "sale"]
    return InsiderSummary(
        purchases=len(bought),
        purchased_value=_total(bought),
        sales=len(sold),
        sold_value=_total(sold),
        currency=currency,
    )


def _total(values: list[float | None]) -> float | None:
    known = [v for v in values if v is not None]
    return sum(known) if len(known) == len(values) else None


def _ratings(rows: pd.DataFrame) -> list[AnalystRatings]:
    """Newest first. A row with no analyst and no target says nothing."""
    out = [
        AnalystRatings(
            seen_on=cast(date, _date(r["snapshot_date"])),
            target_price=_number(r["target_price"]),
            **{
                k: int(_number(r[k]) or 0)
                for k in ("strong_buy", "buy", "hold", "sell", "strong_sell")
            },
        )
        for r in rows.iloc[::-1].to_dict(orient="records")
    ]
    return [
        r
        for r in out
        if r.target_price or r.strong_buy + r.buy + r.hold + r.sell + r.strong_sell > 0
    ]


def _estimates(rows: pd.DataFrame, day: date) -> list[AnalystEstimate]:
    out: list[AnalystEstimate] = []
    for r in rows.to_dict(orient="records"):
        end = cast(date, _date(r["period_end"]))
        if end < day - timedelta(days=ESTIMATE_KEPT_DAYS):
            continue
        seen = r["known_at"]
        estimate = AnalystEstimate(
            period_end=end,
            period=r["period_relative"],
            seen_at=None if pd.isna(seen) else cast(datetime, pd.Timestamp(seen, tz=UTC)),
            eps_avg=_number(r["eps_estimate_avg"]),
            eps_low=_number(r["eps_estimate_low"]),
            eps_high=_number(r["eps_estimate_high"]),
            eps_analysts=_count(r["eps_estimate_n_analysts"]),
            revenue_avg=_number(r["revenue_estimate_avg"]),
            revenue_low=_number(r["revenue_estimate_low"]),
            revenue_high=_number(r["revenue_estimate_high"]),
            revenue_analysts=_count(r["revenue_estimate_n_analysts"]),
        )
        if estimate.eps_avg is not None or estimate.revenue_avg is not None:
            out.append(estimate)
    return sorted(out, key=lambda e: (e.period_end, e.period))


def _holders(rows: pd.DataFrame, kind: HolderKind | None) -> list[CompanyHolder]:
    """Each holder's latest report, largest first."""
    if kind is not None:
        rows = pd.DataFrame(rows.loc[(rows["holder_kind"] == kind).to_numpy()])
    if rows.empty:
        return []
    latest = rows.drop_duplicates(["holder_kind", "name"], keep="last")
    ends = pd.to_datetime(latest["snapshot_date"])
    current = ends >= ends.max() - pd.Timedelta(days=HOLDER_STALE_DAYS)
    out = [
        CompanyHolder(
            name=str(r["name"]),
            kind=r["holder_kind"],
            report_date=cast(date, _date(r["snapshot_date"])),
            shares_pct=_number(r["total_shares_pct"]),
            shares=_number(r["current_shares"]),
            change_shares=_number(r["change_shares"]),
            change_pct=_number(r["change_pct"]),
        )
        for r in latest.loc[current.to_numpy()].to_dict(orient="records")
    ]
    return sorted(out, key=lambda h: (-(h.shares_pct or 0.0), -(h.shares or 0.0), h.name))


def _number(value: Any) -> float | None:
    return None if value is None or pd.isna(value) else float(value)


def _count(value: Any) -> int | None:
    number = _number(value)
    return None if number is None else int(number)


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _date(value: Any) -> date | None:
    if value is None or pd.isna(value):
        return None
    return cast(date, pd.Timestamp(value).date())
