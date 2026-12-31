"""``[ensure]`` settings for :class:`~stonks.ingest.ensure.DataEnsurer`.

A module of its own (no pipeline imports) so ``stonks.config`` can load it
without an import cycle. ``stonks.ingest.ensure`` re-exports it.
"""

from __future__ import annotations

from datetime import date
from typing import Any

from pydantic import BaseModel, Field, field_validator


class EodhdCallCosts(BaseModel):
    """``[sources.eodhd.call_costs]``: what one EODHD request costs in API
    calls, by request kind, as EODHD counts them against the daily allowance
    (REQ-DATA-PERF-4). The defaults are the costs measured on an All-in-one
    account (CLAUDE.md, ``docs/backfill.md``). A request kind not named here
    costs ``other``."""

    #: End-of-day prices, splits, dividends, symbol lists and calendars.
    other: int = Field(default=1, ge=0)
    #: ``/intraday``, ``/news`` and ``/sentiments``.
    intraday: int = Field(default=5, ge=0)
    news: int = Field(default=5, ge=0)
    sentiment: int = Field(default=5, ge=0)
    #: ``/fundamentals``, market cap, insiders and macro indicators.
    fundamentals: int = Field(default=10, ge=0)
    market_cap: int = Field(default=10, ge=0)
    insiders: int = Field(default=10, ge=0)
    macro: int = Field(default=10, ge=0)
    #: One whole exchange's bars for one day (``/eod-bulk-last-day``).
    bulk_day: int = Field(default=100, ge=0)
    #: One window of trade by trade history (``/ticks``). The vendor's pages
    #: disagree on it, so correct it here when the account shows another cost.
    ticks: int = Field(default=1, ge=0)
    #: The account's own usage (``/user``), which EODHD does not count.
    user: int = Field(default=0, ge=0)

    def by_prefix(self) -> tuple[tuple[str, int], ...]:
        """``(path prefix, cost)`` pairs, the first match wins."""
        return (
            ("/eod-bulk-last-day/", self.bulk_day),
            ("/fundamentals/", self.fundamentals),
            ("/historical-market-cap/", self.market_cap),
            ("/insider-transactions", self.insiders),
            ("/macro-indicator/", self.macro),
            ("/intraday/", self.intraday),
            ("/news", self.news),
            ("/sentiments", self.sentiment),
            ("/ticks/", self.ticks),
            ("/user", self.user),
        )

    def cost(self, path: str) -> int:
        """API calls one request to ``path`` (the part after ``/api``) costs."""
        for prefix, cost in self.by_prefix():
            if path.startswith(prefix):
                return cost
        return self.other


class VendorBudgetSettings(BaseModel):
    """``[ensure.vendor_budget]``: on-demand fetches people start (a
    universe or lab ensure) draw from the vendor's one daily allowance and
    stop short of a reserve the daily tick and the backfill keep
    (REQ-QUAL-OPEN-20, ``ingest/vendor_budget.py``). There is no per-person
    share (Owner S6)."""

    #: Off: on-demand fetches are never refused for the budget.
    enabled: bool = True
    #: Part of the daily limit kept for the tick and the backfill.
    reserve_fraction: float = Field(default=0.1, ge=0, lt=1)
    #: A fixed reserve in vendor units; wins over ``reserve_fraction``.
    reserve_calls: int | None = Field(default=None, ge=0)
    #: The daily limit when the vendor does not name one (``None``: unknown,
    #: then nothing is refused).
    daily_limit: int | None = Field(default=None, ge=1)


class EnsureSettings(BaseModel):
    """How the ensurer fetches. Owned by the ingest block; the app reads it
    from the ``[ensure]`` settings section."""

    #: Concurrent fetches (network bound, so more than the core count helps).
    max_workers: int = Field(default=8, ge=1, le=64)
    #: Requests per second per source id; others use the default.
    requests_per_second: dict[str, float] = Field(
        default_factory=lambda: {"eodhd": 10.0, "yahoo": 2.0}
    )
    default_requests_per_second: float = Field(default=5.0, gt=0)
    #: Data plan per source id (see :func:`stonks.ingest.ensure.vendor_limits`).
    #: EODHD defaults to the free tier, the safe assumption.
    plans: dict[str, str] = Field(default_factory=lambda: {"eodhd": "free"})
    #: The day each source's paid plan ends, by source id, ``None`` when not
    #: recorded. The ``data_plan_reminders`` job tells the admins 30, 7 and 1
    #: days before (REQ-DATA-LOSS-5), and the absence list shows it when it
    #: falls in the dates (REQ-OPS-ABS-7). Editable in the console (Settings,
    #: Data plan).
    plan_ends: dict[str, date | None] = Field(default_factory=lambda: {"eodhd": None})
    #: Days of daily history each data plan serves, by source id and plan
    #: (``0``: no limit). EODHD's free tier serves one year (REQ-DATA-PERF-4).
    history_days: dict[str, dict[str, int]] = Field(
        default_factory=lambda: {"eodhd": {"free": 365, "all_in_one": 0}}
    )

    @field_validator("plan_ends", mode="before")
    @classmethod
    def _blank_is_no_end(cls, value: Any) -> Any:
        """A blank end date from the console clears it."""
        if isinstance(value, dict):
            return {
                k: (None if isinstance(v, str) and not v.strip() else v) for k, v in value.items()
            }
        return value

    #: Use one ``fetch_bulk_eod`` call per exchange and day when the plan allows.
    bulk: bool = False
    #: Bulk only when an exchange misses at most this many business days...
    bulk_max_days: int = Field(default=5, ge=1, le=31)
    #: ...across at least this many tickers.
    bulk_min_tickers: int = Field(default=20, ge=1)
    #: Tickers fetched ahead of the writer.
    prefetch_window: int = Field(default=64, ge=1)
    #: Bars fetched ahead of the writer, about (bounds memory: a bar takes
    #: over 1 KB). One ticker is always fetched ahead, however long.
    prefetch_bars: int = Field(default=500_000, ge=1)
    #: Empty answers for the last this-many days are asked again next time
    #: (the vendor may not have published them yet).
    settle_days: int = Field(default=14, ge=0)
    #: Stored daily bars fetched again before each trailing gap. Their
    #: ``adj_close / close`` is compared with the stored one, so a split or
    #: dividend the vendor applied since the last fetch is noticed (DS-01).
    overlap_bars: int = Field(default=5, ge=0, le=100)
    #: Relative change of ``adj_close / close`` on an overlapping bar that
    #: counts as a new adjustment and triggers a full history re-fetch.
    adjustment_tolerance: float = Field(default=5e-4, gt=0)
    #: The global vendor budget on-demand fetches draw from (Owner S6).
    vendor_budget: VendorBudgetSettings = Field(default_factory=VendorBudgetSettings)
