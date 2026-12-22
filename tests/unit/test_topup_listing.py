"""The backfill top-up lists every weekday since an exchange's first
fetched ticker, so a long stop never leaves a hole in the series."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

from stonks.ingest.backfill.phases.daily_topup import DailyTopupPhase
from stonks.ingest.backfill.settings import BackfillSettings


class _State:
    def __init__(self, done: dict[str, date]) -> None:
        self._done = done

    def done_since(self, phase: str) -> dict[str, date]:
        return dict(self._done) if phase == "daily" else {}


def _keys(lake, done: dict[str, date], today: date) -> list[str]:
    ctx = SimpleNamespace(
        lake=lake,
        state=_State(done),
        settings=BackfillSettings(),
        today=today,
        clock=lambda: datetime.combine(today, datetime.min.time(), UTC),
    )
    return [u.key for u in DailyTopupPhase().list_units(ctx)]


def test_a_stop_longer_than_the_lookback_leaves_no_unlisted_day(lake):
    # daily history fetched on Friday 13 Nov, then the app stood still for
    # five weeks: every weekday since is still listed
    keys = _keys(lake, {"AAA.US": date(2026, 11, 13)}, today=date(2026, 12, 21))
    assert keys[0] == "US:2026-11-13"
    assert keys[-1] == "US:2026-12-18"
    assert len(keys) == 26  # weekdays 13 Nov to 18 Dec
    assert "US:2026-11-23" in keys  # more than ten days before today


def test_each_exchange_starts_at_its_own_first_fetched_ticker(lake):
    keys = _keys(
        lake,
        {"AAA.US": date(2026, 12, 16), "BBB.US": date(2026, 12, 1), "X.LSE": date(2026, 12, 17)},
        today=date(2026, 12, 18),
    )
    assert [k for k in keys if k.startswith("LSE:")] == ["LSE:2026-12-17"]
    us = [k for k in keys if k.startswith("US:")]
    assert us[0] == "US:2026-12-01" and us[-1] == "US:2026-12-17"
