"""On-demand vendor calls draw from the one global daily budget and never
touch the reserve the tick and backfill need (REQ-QUAL-OPEN-20,
REQ-UNIV-OPEN-4, REQ-DATA-ENS-9; Owner S6, DATA9)."""

from __future__ import annotations

from datetime import date

import pytest

from stonks.core.interval import Interval
from stonks.ingest.ensure_settings import VendorBudgetSettings
from stonks.ingest.sources.base import ApiUsage
from stonks.ingest.vendor_budget import (
    VendorBudget,
    VendorBudgetExhausted,
    estimate_calls,
)


def _budget(used: int | None, limit: int | None = 1000, **kw) -> VendorBudget:
    usage = None if used is None else ApiUsage(used_today=used, daily_limit=limit)
    return VendorBudget(lambda: usage, VendorBudgetSettings(**kw))


def test_the_default_reserve_is_a_tenth_of_the_daily_limit():
    s = VendorBudgetSettings()
    assert s.enabled and s.reserve_fraction == pytest.approx(0.1)
    assert _budget(0).room() == 900


def test_a_call_inside_the_budget_passes():
    _budget(800).check(100)  # 800 + 100 <= 900


def test_a_call_that_would_reach_into_the_reserve_is_refused_with_a_plain_reason():
    with pytest.raises(VendorBudgetExhausted) as exc:
        _budget(850).check(100)
    message = str(exc.value)
    assert "100" in message and "50" in message
    assert "midnight UTC" in message
    assert exc.value.needed == 100 and exc.value.room == 50


def test_a_fixed_reserve_wins_over_the_fraction():
    assert _budget(0, reserve_calls=300).room() == 700


def test_unknown_usage_never_blocks():
    """P49: a vendor that cannot say how much was used never stalls a fetch."""
    _budget(None).check(10_000)

    def broken() -> ApiUsage:
        raise OSError("no network")

    VendorBudget(broken, VendorBudgetSettings()).check(10_000)


def test_a_limit_from_settings_is_used_when_the_vendor_names_none():
    assert _budget(100, limit=None).room() is None
    assert _budget(100, limit=None, daily_limit=1000).room() == 800


def test_turned_off_it_never_refuses():
    _budget(999, enabled=False).check(10_000)


def test_nothing_to_fetch_costs_nothing():
    _budget(999).check(0)


def test_estimate_counts_each_gap_at_its_interval_cost():
    week = (date(2026, 12, 14), date(2026, 12, 18))
    gaps = {"A.US": [week, week], "B.US": [week]}
    assert estimate_calls(gaps, Interval.DAY_1) == 3
    assert estimate_calls(gaps, Interval.MIN_5) == 15


def test_a_long_daily_history_also_counts_its_split_list():
    """The free plan serves one year at most, so its small allowance never
    pays for split lists it will hardly need."""
    year, decade = (date(2025, 12, 24), date(2026, 12, 24)), (date(2016, 1, 4), date(2026, 12, 24))
    assert estimate_calls({"A.US": [year]}, Interval.DAY_1) == 1
    assert estimate_calls({"A.US": [decade]}, Interval.DAY_1) == 2
    assert estimate_calls({"A.US": [decade]}, Interval.MIN_5) == 5
