"""``[accounts.quotas]``: what one person may use per day (docs/signup.md).

An integer is a limit, ``0`` allows none, an empty value (``None``) means
no limit. Days are UTC dates, like the EODHD credit counter. Admins are
exempt. ``users.quota_overrides_json`` overrides single keys for one person.

Every default is ``None`` (Owner S6: a family install has no per-person
quotas; only the global vendor budget applies, see
``ingest/vendor_budget.py``). The keys stay so an admin can set one.
"""

from __future__ import annotations

from typing import Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

__all__ = ["DAILY_KINDS", "QUOTA_KINDS", "QuotaKind", "QuotaSettings"]

QuotaKind = Literal[
    "lab_jobs_per_day",
    "lab_jobs_running",
    "vendor_credits_per_day",
    "price_alerts_active",
    "screen_alerts_active",
    "assistant_messages_per_day",
    "data_exports_per_day",
    "portfolios_active",
    "subscriptions_active",
]
QUOTA_KINDS: tuple[str, ...] = get_args(QuotaKind)
#: Kinds that reset at the next UTC midnight (``Retry-After`` points there).
DAILY_KINDS = frozenset(k for k in QUOTA_KINDS if k.endswith("_per_day"))


class QuotaSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    #: Backtests, lab runs and sweeps submitted in a UTC day.
    lab_jobs_per_day: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Lab jobs queued or running at once.
    lab_jobs_running: int | None = Field(default=None, ge=0, le=10_000_000)
    #: EODHD cost units spent by on-demand fetches the person starts.
    vendor_credits_per_day: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Price alerts that are on.
    price_alerts_active: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Screen alerts that are on.
    screen_alerts_active: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Messages to the assistant in a UTC day.
    assistant_messages_per_day: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Data exports requested in a UTC day.
    data_exports_per_day: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Portfolios that are not archived. Every book runs in the daily tick.
    portfolios_active: int | None = Field(default=None, ge=0, le=10_000_000)
    #: Strategy follows that are on, across all of the person's books.
    subscriptions_active: int | None = Field(default=None, ge=0, le=10_000_000)

    def limit(self, kind: str) -> int | None:
        return getattr(self, kind)
