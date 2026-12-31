"""Corporate actions, point-in-time membership and short books in the
intraday backtest, each in parity with the bar backtester on the same
minute bars (REQ-ADV-ENGINE-9, P13, P14)."""

from __future__ import annotations

from typing import Any

import pandas as pd
import pytest

from stonks.backtest.engine import BacktestConfig, Backtester
from stonks.backtest.intraday import IntradayBacktestConfig, IntradayBacktester
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.core.corporate_actions import CorporateActions, Dividend, Split
from stonks.core.interval import Interval
from stonks.core.types import Order, Portfolio
from stonks.execution.borrow import BorrowSettings, FlatBorrow
from stonks.execution.margin import MarginSettings
from tests.unit.engine.minute_lake import (
    DAYS,
    TICKERS,
    MinuteMomentum,
    minute_frame,
    minute_lake,
    session_minutes,
)

AAA, BBB = TICKERS


class _Actions:
    def __init__(self, actions: CorporateActions) -> None:
        self.actions = actions

    def load(self, tickers: Any) -> CorporateActions:
        return self.actions


class SignedMomentum(MinuteMomentum):
    """Minute momentum that may short: the signed return, long or short."""

    id = "signed_momentum"
    supports_short = True

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        bars = lake.get_bars(ticker, Interval.MIN_1, None, None)
        n = int(self.params["lookback"])
        if len(bars) <= n:
            return None
        closes = bars["close"].astype(float).to_numpy()
        return float(closes[-1] / closes[-1 - n] - 1.0)


@pytest.fixture(scope="module")
def lake():
    lk = minute_lake()
    lk.upsert_universe_membership(
        pd.DataFrame(
            [
                # AAA leaves at the end of the first day, BBB joins on the second
                {"universe_id": "u", "ticker": AAA, "start_date": DAYS[0], "end_date": DAYS[1]},
                {"universe_id": "u", "ticker": BBB, "start_date": DAYS[1], "end_date": None},
            ]
        )
    )
    yield lk
    lk.close()


def _broker(allow_short: bool = False) -> SimulatedBroker:
    if not allow_short:
        return SimulatedBroker(Portfolio(cash=100_000.0), slippage_bps=2.0, fee_per_trade=1.0)
    return SimulatedBroker(
        Portfolio(cash=100_000.0),
        slippage_bps=2.0,
        fee_per_trade=1.0,
        margin=MarginSettings(model="reg_t").build(),
        borrow=FlatBorrow(BorrowSettings(fee_rate_annual={"equity": 0.05})),
        allow_short=True,
    )


def _run_both(lake, strategy_cls=MinuteMomentum, *, actions=None, allow_short=False, **kw):
    common: dict[str, Any] = {
        "start": DAYS[0],
        "end": DAYS[-1],
        "universe": TICKERS,
        "construction": "equal_weight_top_n",
        "allow_short": allow_short,
        **kw,
    }
    provider = _Actions(actions or CorporateActions())
    ib = _broker(allow_short)
    intraday = IntradayBacktester(
        [strategy_cls({"lookback": 10})],
        ib,
        lake,
        IntradayBacktestConfig(**common),
        corporate_actions=provider,
    ).run()
    bb = _broker(allow_short)
    bars = Backtester(
        [strategy_cls({"lookback": 10})],
        bb,
        lake,
        BacktestConfig(interval=Interval.MIN_1, **common),
        corporate_actions=provider,
    ).run()
    return intraday, ib, bars, bb


def _fills(b: SimulatedBroker) -> list[tuple]:
    return [
        (f.order_client_id, f.ticker, f.side, round(f.quantity, 9), round(f.price, 9), f.filled_at)
        for f in b.fills
    ]


def test_splits_and_dividends_apply_as_in_the_bar_backtester(lake) -> None:
    actions = CorporateActions.from_events(
        [Split(AAA, DAYS[1], 2.0), Dividend(BBB, DAYS[1], 0.5), Dividend(AAA, DAYS[1], 0.25)]
    )
    intraday, ib, bars, bb = _run_both(lake, actions=actions, dividend_withholding_rate=0.15)
    assert intraday.corporate_actions, "a held position met an event"
    assert intraday.corporate_actions == bars.corporate_actions
    assert _fills(ib) == _fills(bb)
    assert intraday.equity_curve == pytest.approx(bars.equity_curve, rel=1e-12)


def test_a_split_resizes_the_held_position(lake) -> None:
    actions = CorporateActions.from_events([Split(AAA, DAYS[1], 2.0), Split(BBB, DAYS[1], 2.0)])
    intraday, _, _, _ = _run_both(lake, actions=actions)
    splits = [r for r in intraday.corporate_actions if r.kind == "split"]
    assert splits
    for r in splits:
        assert r.quantity_after == pytest.approx(2.0 * r.quantity_before)


def test_point_in_time_membership_matches_the_bar_backtester(lake) -> None:
    intraday, ib, bars, bb = _run_both(lake, universe_id="u", reused_members=())
    assert _fills(ib) == _fills(bb)
    assert intraday.equity_curve == pytest.approx(bars.equity_curve, rel=1e-12)
    for f in ib.fills:
        day = f.filled_at.date()
        if f.side == "buy":
            # a buy fills on the decision's day or the next bar, never for
            # a name that was not a member when it was decided
            assert (f.ticker, day) != (BBB, DAYS[0])
    assert any(f.ticker == AAA and f.side == "sell" for f in ib.fills)


def test_short_books_match_the_bar_backtester(lake) -> None:
    intraday, ib, bars, bb = _run_both(lake, SignedMomentum, allow_short=True)
    assert any(f.side == "sell" for f in ib.fills)
    shorted = any(q < 0 for q in ib.fetch_portfolio().positions.values()) or any(
        "sell_short" in f.order_client_id or ":short" in f.order_client_id for f in ib.fills
    )
    assert _fills(ib) == _fills(bb)
    assert intraday.equity_curve == pytest.approx(bars.equity_curve, rel=1e-9)
    assert intraday.short_book is not None and bars.short_book is not None
    assert len(intraday.short_book.exposure) == len(bars.short_book.exposure)
    assert intraday.short_book.financing == bars.short_book.financing
    assert shorted or any(p.short > 0 for p in intraday.short_book.exposure)


def test_the_book_and_the_broker_must_agree_on_shorts(lake) -> None:
    config = IntradayBacktestConfig(start=DAYS[0], end=DAYS[-1], universe=TICKERS)
    bt = IntradayBacktester([SignedMomentum({"lookback": 10})], _broker(True), lake, config)
    with pytest.raises(ValueError, match="allow_short"):
        bt.run()


class ShortThenBuy(MinuteMomentum):
    """Shorts 400 AAA at the first bar and buys 4,000 BBB after the tenth."""

    id = "short_then_buy"
    supports_short = True

    def estimate_return(self, ticker: str, as_of: Any, lake: Any) -> float | None:
        return 1.0

    def decide(self, my_picks: Any, portfolio: Any, prices: Any, as_of: Any) -> list[Order]:
        self.bar = getattr(self, "bar", 0) + 1
        if self.bar == 1:
            return [Order("s1", AAA, "sell", 400.0)]
        if self.bar == 10:
            return [Order("b1", BBB, "buy", 4_000.0)]
        return []


def test_a_held_short_with_no_bar_that_minute_still_ties_up_margin() -> None:
    """The buy gets the same shares whether or not the short it is held
    beside has a bar in the minute it fills."""
    frame = minute_frame(days=DAYS[:1])
    for col, value in {"open": 100.0, "high": 100.0, "low": 100.0, "close": 100.0}.items():
        frame[col] = value
    frame["adj_close"], frame["volume"] = 100.0, 1_000_000.0
    fills = session_minutes(DAYS[0])[10]
    gap = frame[~((frame["ticker"] == AAA) & (frame["timestamp"] == fills))]
    bought = []
    for bars in (frame, gap):
        lk = minute_lake(bars)
        broker = _broker(True)
        IntradayBacktester(
            [ShortThenBuy({"lookback": 10})],
            broker,
            lk,
            IntradayBacktestConfig(start=DAYS[0], end=DAYS[0], universe=TICKERS, allow_short=True),
        ).run()
        [fill] = [f for f in broker.fills if f.ticker == BBB]
        assert fill.filled_at.replace(tzinfo=None) == fills
        bought.append(fill.quantity)
        lk.close()
    assert bought[0] == pytest.approx(bought[1])
    assert 0 < bought[1] < 4_000.0
