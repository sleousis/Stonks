"""The backfill top-up keeps one adjustment basis per series: each bulk
day is fetched with the stored day before it, so a split or dividend
since the last fetch rescales the older bars (BE-09)."""

from __future__ import annotations

from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd

from stonks.core.interval import Interval
from stonks.ingest.backfill.phases.daily_topup import DailyTopupPhase
from stonks.ingest.backfill.service import make_pipeline_factory
from stonks.ingest.backfill.settings import BackfillSettings
from stonks.ingest.backfill.state import Unit
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.schemas import RawPriceBar
from tests.fixtures.universes import seed_daily_bars

NOW = datetime(2026, 10, 14, 9, 0, tzinfo=UTC)  # Wednesday
SPLIT = date(2026, 10, 13)  # 2:1, ex on Tuesday


def _bar(day: date, close: float, adj: float) -> RawPriceBar:
    return RawPriceBar(
        ticker="AAA.US",
        date=day,
        open=close,
        high=close * 1.01,
        low=close * 0.99,
        close=close,
        adj_close=adj,
        volume=1000,
    )


class _Vendor:
    """Bulk days as the vendor sends them after the split: every day
    before it is adjusted by one half."""

    source_id = "eodhd"

    def __init__(self) -> None:
        self.days: list[date] = []

    def fetch_bulk_eod(self, exchange: str, day: date) -> list[RawPriceBar]:
        self.days.append(day)
        if day >= SPLIT:
            return [_bar(day, 50.0, 50.0)]
        return [_bar(day, 100.0, 50.0)]


def _ctx(lake, vendor: _Vendor):
    return SimpleNamespace(
        source=vendor,
        lake=lake,
        make_pipeline=make_pipeline_factory(lake, DataQualityConfig(), 5e-4, clock=lambda: NOW),
        settings=BackfillSettings(),
        should_stop=lambda: False,
        should_give_way=lambda: False,
        heartbeat=lambda detail: None,
        clock=lambda: NOW,
        today=NOW.date(),
    )


def _adj(lake) -> dict[date, float]:
    frame = lake.get_bars("AAA.US", Interval.DAY_1, datetime(2026, 9, 1), datetime(2026, 10, 14))
    return {
        pd.Timestamp(ts).date(): float(a)
        for ts, a in zip(frame["timestamp"], frame["adj_close"], strict=True)
    }


def test_a_split_between_the_full_fetch_and_the_topup_rescales_the_older_bars(lake):
    # the daily phase stored the history on Monday 12 Oct, before the split
    seed_daily_bars(lake, "AAA.US", date(2026, 9, 1), date(2026, 10, 12), close=100.0)
    vendor = _Vendor()
    ctx = _ctx(lake, vendor)
    phase = DailyTopupPhase()
    phase._done = {"AAA.US": date(2026, 10, 12)}
    unit = Unit("daily_topup", f"US:{SPLIT.isoformat()}", "US", 0, None, 0)
    rows = phase.fetch(ctx, unit)
    out = phase.write(ctx, [(unit, rows)])
    assert out[unit.key].error is None
    adj = _adj(lake)
    # one basis: no fake halving of adj_close across the split
    assert adj[date(2026, 10, 9)] == 50.0
    assert adj[date(2026, 10, 12)] == 50.0
    assert adj[SPLIT] == 50.0


def test_the_day_before_is_fetched_once_per_run_and_exchange(lake):
    seed_daily_bars(lake, "AAA.US", date(2026, 9, 1), date(2026, 10, 9), close=100.0)
    vendor = _Vendor()
    ctx = _ctx(lake, vendor)
    phase = DailyTopupPhase()
    phase._done = {"AAA.US": date(2026, 10, 9)}
    for day in (date(2026, 10, 12), SPLIT):
        unit = Unit("daily_topup", f"US:{day.isoformat()}", "US", 0, None, 0)
        phase.write(ctx, [(unit, phase.fetch(ctx, unit))])
    # Friday as the overlap of Monday; Monday was fetched in this run
    assert vendor.days == [date(2026, 10, 12), date(2026, 10, 9), SPLIT]
    adj = _adj(lake)
    assert {adj[date(2026, 10, 8)], adj[date(2026, 10, 12)], adj[SPLIT]} == {50.0}


def test_a_new_run_fetches_the_overlap_again(lake):
    """The phase object lives as long as the process, so each run's
    listing forgets the days an earlier run fetched."""
    seed_daily_bars(lake, "AAA.US", date(2026, 9, 1), date(2026, 10, 9), close=100.0)
    vendor = _Vendor()
    ctx = _ctx(lake, vendor)
    done = {"daily": {"AAA.US": date(2026, 10, 9)}, "daily_topup": {}}
    ctx.state = SimpleNamespace(done_since=done.__getitem__)
    phase = DailyTopupPhase()
    monday = Unit("daily_topup", "US:2026-10-12", "US", 0, None, 0)
    phase.fetch(ctx, monday)
    # the next run, with Friday and Monday stored
    done["daily_topup"] = {f"US:2026-10-{d:02}": date(2026, 10, 13) for d in (9, 12)}
    list(phase.list_units(ctx))
    tuesday = Unit("daily_topup", f"US:{SPLIT.isoformat()}", "US", 0, None, 0)
    phase.fetch(ctx, tuesday)
    assert vendor.days == [date(2026, 10, 12), date(2026, 10, 9), SPLIT, date(2026, 10, 12)]
