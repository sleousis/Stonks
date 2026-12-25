"""What the calendar and news reads return. Plain pydantic models: the API
serves them as they are."""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel

from stonks.app.serialize import UtcDatetime
from stonks.calendars.importance import Importance
from stonks.ingest.calendar_schemas import Comparison, DateStatus, ReportTiming


class EarningsEvent(BaseModel):
    ticker: str
    #: The instrument's name when the lake knows it.
    name: str | None = None
    period_end: date
    report_date: date
    before_after_market: ReportTiming | None = None
    #: Whether the company confirmed ``report_date`` or it is an estimate
    #: (REQ-UNIV-CAL-5). ``None`` when the source does not say.
    date_status: DateStatus | None = None
    #: The market open the report comes before, or the close it comes after
    #: (UTC). Null without a timing, or when no calendar covers the day.
    session_edge_at: UtcDatetime | None = None
    #: The exchange's own time zone, so the console shows its local time
    #: next to the person's (REQ-UNIV-CAL-19). ``report_date`` is a date
    #: there and never moves.
    exchange_time_zone: str | None = None
    currency: str | None = None
    eps_estimate: float | None = None
    eps_actual: float | None = None
    eps_difference: float | None = None
    surprise_percent: float | None = None


class DividendEvent(BaseModel):
    ticker: str
    name: str | None = None
    ex_date: date
    amount: float | None = None
    currency: str | None = None
    record_date: date | None = None
    pay_date: date | None = None
    declaration_date: date | None = None


class FilingEvent(BaseModel):
    """A current report (8-K) a company filed (roadmap 23.13)."""

    ticker: str
    name: str | None = None
    form: str
    #: When the regulator accepted it (UTC).
    accepted_at: UtcDatetime
    #: Item codes (``2.02``) and what each announces.
    items: list[str] = []
    item_names: list[str] = []
    url: str | None = None


class EconomicEvent(BaseModel):
    country: str
    event_time: UtcDatetime
    event_type: str
    comparison: Comparison
    period: str | None = None
    actual: float | None = None
    previous: float | None = None
    estimate: float | None = None
    change: float | None = None
    change_pct: float | None = None
    #: How much the release tends to move markets, rated from its type
    #: when read (:mod:`stonks.calendars.importance`).
    importance: Importance = "low"


class NewsItem(BaseModel):
    ticker: str
    published_at: UtcDatetime
    title: str
    url: str | None = None
    source_name: str | None = None
    #: Polarity from -1 (negative) to 1 (positive), when the vendor scores it.
    sentiment: float | None = None
    tags: list[str] = []


class SentimentDay(BaseModel):
    ticker: str
    day: date
    sentiment: float | None = None
    article_count: int | None = None
