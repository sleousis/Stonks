"""An intraday backtest that fills from stored trades (REQ-LEAD-TICK-4): the
share of fills from trades, quotes and bars, and the same test on bars alone
beside it."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from stonks.app.lab import BacktestRequest, StrategyRef, backtest_report
from stonks.core.interval import Interval
from stonks.raw_trades.settings import RawTradeSettings
from stonks.raw_trades.store import RawTradeStore
from stonks.store.lake import DuckDBLake
from stonks.strategies.examples.buy_and_hold import BuyAndHold

BAH = "stonks.strategies.examples.buy_and_hold:BuyAndHold"
OPEN = datetime(2026, 3, 18, 13, 30, tzinfo=UTC)


@pytest.fixture
def minutes(settings, seeded, tmp_path):
    """Twenty minute bars of UP.US at 100, with a store of raw trades."""
    settings.raw_trades = RawTradeSettings(dir=str(tmp_path / "raw"))
    with DuckDBLake(settings.lake.path) as lake:
        lake.upsert_bars(
            pd.DataFrame(
                {
                    "ticker": "UP.US",
                    "timestamp": [OPEN + timedelta(minutes=i) for i in range(20)],
                    "open": 100.0,
                    "high": 101.0,
                    "low": 99.0,
                    "close": 100.0,
                    "adj_close": 100.0,
                    "volume": 1_000,
                }
            ),
            interval=Interval.MIN_1,
        )
    return RawTradeStore(settings.raw_trades.dir)


def _request(**over: object) -> BacktestRequest:
    body = {
        "strategy": StrategyRef(class_path=BAH, params={"ticker": "UP.US", "allocation": 0.5}),
        "universe": ["UP.US"],
        "start": "2026-03-18",
        "end": "2026-03-19",
        "interval": "1m",
        "slippage_bps": 1.0,
        "fill_from": "trades",
    }
    return BacktestRequest.model_validate(body | over)


def _store_trades(store: RawTradeStore, price: float) -> None:
    base = OPEN.replace(tzinfo=None)
    store.save_history(
        "UP.US",
        OPEN.date(),
        pd.DataFrame(
            {
                "timestamp": [base + timedelta(seconds=10 * i) for i in range(120)],
                "price": [price] * 120,
                "size": [500.0] * 120,
                "seq": list(range(120)),
            }
        ),
    )


def test_the_result_says_which_fills_used_trades_beside_the_bars(services, minutes) -> None:
    _store_trades(minutes, 100.9)
    result = services.lab.run_backtest(_request())
    sources = result.fill_sources
    assert sources is not None
    assert (sources.trades, sources.quotes, sources.bars) == (1, 0, 0)
    assert sources.trades_share == 1.0
    assert result.trades[0].entry_px == pytest.approx(100.9 * 1.0001)
    on_bars = services.lab.run_backtest(_request(fill_from="bars"))
    assert on_bars.fill_sources is None
    assert sources.bar_only.final_return == on_bars.final_return
    assert sources.bar_only.trade_count == on_bars.trade_count
    assert result.final_return < on_bars.final_return  # the trades cost more


class _BuysOnceEver(BuyAndHold):
    """Remembers its buy, as a strategy somebody wrote may do."""

    bought = False

    def decide(self, my_picks, portfolio, prices, as_of):
        if self.bought:
            return []
        orders = super().decide(my_picks, portfolio, prices, as_of)
        self.bought = bool(orders)
        return orders


def test_the_bar_only_test_starts_with_a_strategy_that_remembers_nothing(settings, minutes) -> None:
    _store_trades(minutes, 100.9)
    strategy = _BuysOnceEver({"ticker": "UP.US", "allocation": 0.5})
    with DuckDBLake(settings.lake.path) as lake:
        report, _ = backtest_report(settings, strategy, _request(), lake)
    assert report.fill_sources is not None and report.fill_sources.trades == 1
    assert report.fill_sources.bar_only.final_return != 0.0


def test_with_nothing_stored_every_fill_says_bars(services, minutes) -> None:
    result = services.lab.run_backtest(_request())
    assert result.fill_sources is not None
    assert (result.fill_sources.bars, result.fill_sources.bars_share) == (1, 1.0)
    assert result.fill_sources.bar_only.final_return == result.final_return


def test_daily_bars_cannot_fill_from_trades(client) -> None:
    body = _request(fill_from="bars").model_dump(mode="json") | {
        "interval": "1d",
        "fill_from": "trades",
    }
    resp = client.post(
        "/api/lab/backtests", json=body, headers={"Authorization": "Bearer test-token-123"}
    )
    assert resp.status_code == 422
    assert "shorter than a day" in resp.text
