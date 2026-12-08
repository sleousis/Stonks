"""The backfill progress detail shows the calls left today against the
daily budget, and the calls left for the whole fill separately (it used to
read "606,124 of 85,000 calls left today", mixing the two)."""

from __future__ import annotations

from datetime import date

from stonks.app.backfill_job import calls_detail
from stonks.ingest.backfill.service import BackfillStatus, PhaseStatus
from stonks.ingest.backfill.state import DayCalls


def _status(*, calls: int, vendor_used: int | None, budget: int, left: int) -> BackfillStatus:
    phase = PhaseStatus("daily", "Daily prices", True, 10, 0, 0, 5, 10, 100, left)
    today = DayCalls(date(2026, 12, 7), calls, vendor_used, None, None)
    return BackfillStatus(phases=[phase], today=today, daily_budget=budget)


def test_calls_left_today_is_the_budget_less_todays_calls():
    report = _status(calls=12_000, vendor_used=None, budget=85_000, left=606_124)
    assert report.calls_left_today == 73_000
    assert report.calls_left == 606_124


def test_the_vendor_count_wins_when_it_is_higher():
    report = _status(calls=1_000, vendor_used=30_000, budget=85_000, left=10)
    assert report.calls_left_today == 55_000


def test_calls_left_today_never_goes_below_zero():
    report = _status(calls=90_000, vendor_used=None, budget=85_000, left=10)
    assert report.calls_left_today == 0


def test_detail_keeps_today_and_the_total_apart():
    report = _status(calls=12_000, vendor_used=None, budget=85_000, left=606_124)
    assert calls_detail(report) == (
        "73,000 of 85,000 calls left today, about 606,124 calls left in all"
    )
