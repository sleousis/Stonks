"""The backfill top-up refuses a bulk day that repeats the day before
(REQ-DATA-QUAL-14)."""

from __future__ import annotations

from datetime import date
from types import SimpleNamespace

from stonks.ingest.backfill.phases.daily_topup import DailyTopupPhase
from stonks.ingest.backfill.state import Unit
from stonks.ingest.quality_config import DataQualityConfig
from stonks.ingest.schemas import RawPriceBar
from tests.fixtures.universes import seed_daily_bars

DAY = date(2025, 6, 26)
TICKERS = [f"T{i}.US" for i in range(60)]


def _bar(ticker: str, close: float) -> RawPriceBar:
    return RawPriceBar(
        ticker=ticker,
        date=DAY,
        open=close,
        high=close * 1.01,
        low=close * 0.99,
        close=close,
        adj_close=close,
        volume=10,
    )


class _Pipeline:
    quality_config = DataQualityConfig()

    def __init__(self) -> None:
        self.runs: list[list[str]] = []

    def run_prices(self, tickers, since=None, until=None):
        self.runs.append(list(tickers))
        return SimpleNamespace(tickers_ok=len(tickers), tickers_failed=0)


def _ctx(lake, pipeline: _Pipeline):
    return SimpleNamespace(
        lake=lake,
        source=SimpleNamespace(source_id="fake"),
        make_pipeline=lambda src: pipeline,
        settings=SimpleNamespace(write_chunk_tickers=1000),
        should_stop=lambda: False,
        should_give_way=lambda: False,
        heartbeat=lambda detail: None,
    )


def _write(lake, close: float):
    for t in TICKERS:
        seed_daily_bars(lake, t, date(2025, 6, 2), date(2025, 6, 25))
    phase = DailyTopupPhase()
    phase._done = dict.fromkeys(TICKERS, date(2025, 6, 1))
    unit = Unit("daily_topup", f"US:{DAY.isoformat()}", "US", 0, None, 0)
    pipeline = _Pipeline()
    rows = [_bar(t, close) for t in TICKERS]
    out = phase.write(_ctx(lake, pipeline), [(unit, rows)])
    return out[unit.key], pipeline


def test_a_bulk_day_repeating_yesterday_fails_the_unit_and_stores_nothing(lake):
    outcome, pipeline = _write(lake, close=10.0)  # the seeded close
    assert outcome.error is not None and "stale bulk day" in outcome.error
    assert pipeline.runs == []


def test_a_live_bulk_day_is_stored(lake):
    outcome, pipeline = _write(lake, close=10.5)
    assert outcome.error is None
    assert sum(len(r) for r in pipeline.runs) == 60
