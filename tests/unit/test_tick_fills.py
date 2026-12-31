"""Fills from stored trades and quotes (REQ-LEAD-TICK-4)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

import pandas as pd
import pytest

from stonks.backtest.costs import AssetClassCosts, CostModelSettings, FixedCostModel, Trade
from stonks.backtest.fills import BarQuote, FillModelSettings, ImmediateFillModel
from stonks.backtest.simulated_broker import SimulatedBroker
from stonks.backtest.tick_fills import (
    BarOnlyResult,
    StoredTicks,
    TickFillModel,
    count_sources,
)
from stonks.core.interval import Interval
from stonks.core.types import Order, Portfolio

START = datetime(2026, 12, 21, 14, 30, tzinfo=UTC)
DAY = START.date()
MINUTE = 60 / 86_400
#: (second, price, size): an open at 10, a rise, a fall below 10, a late one.
PRINTS = [(1, 10.0, 100.0), (5, 10.5, 100.0), (20, 9.5, 200.0), (40, 10.2, 100.0)]
BAR = BarQuote(open=10.0, high=10.5, low=9.5, volume=500, bar_days=MINUTE, start=START)
#: What the same test on bars alone gave.
ALONE = BarOnlyResult(0.1, 1.0, -0.1, 3, 2.0)


class FakeStore:
    def __init__(
        self,
        trades: list[tuple[float, float, float]] | None = None,
        quotes: list[tuple[float, float, float]] | None = None,
    ) -> None:
        base = START.replace(tzinfo=None)
        self.reads = 0
        self._trades = pd.DataFrame(
            [(base + timedelta(seconds=s), p, z, i) for i, (s, p, z) in enumerate(trades or [])],
            columns=["timestamp", "price", "size", "seq"],
        )
        self._quotes = pd.DataFrame(
            [(base + timedelta(seconds=s), b, a) for s, b, a in quotes or []],
            columns=["timestamp", "bid", "ask"],
        )

    def days(self) -> list[date]:
        return [DAY]

    def trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        self.reads += 1
        return self._trades if ticker == "A.US" else self._trades.head(0)

    def quotes(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
        return self._quotes if ticker == "A.US" else self._quotes.head(0)


def _model(store: FakeStore, bars: Any = None, *, before: date | None = None) -> TickFillModel:
    ticks = StoredTicks(store, before=before or DAY + timedelta(days=1))
    return TickFillModel(bars or ImmediateFillModel(), ticks)


def _order(quantity: float, side: str = "buy", kind: str = "market", **kw: Any) -> Order:
    names = {"client_id": "o1", "ticker": "A.US"} | kw
    return Order(side=side, quantity=quantity, order_type=kind, **names)  # type: ignore[arg-type]


# ---- trades -----------------------------------------------------------------


def test_an_order_takes_the_trades_as_they_came() -> None:
    model = _model(FakeStore(PRINTS))
    decision = model.decide(_order(150), BAR)
    assert decision.quantity == 150
    assert decision.price == pytest.approx((100 * 10.0 + 50 * 10.5) / 150)
    assert model.source_of("o1") == "trades"


def test_it_never_fills_more_than_was_traded() -> None:
    decision = _model(FakeStore(PRINTS)).decide(_order(1_000), BAR)
    assert (decision.quantity, decision.carry) == (500, 500)


def test_it_takes_its_share_of_each_trade() -> None:
    bars = FillModelSettings(max_participation=0.1).build()
    decision = _model(FakeStore(PRINTS), bars).decide(_order(30), BAR)
    # 10 shares at 10, 10 at 10.5 and 10 of the 20 on offer at 9.5
    assert decision.quantity == 30
    assert decision.price == pytest.approx(10.0)
    capped = _model(FakeStore(PRINTS), bars).decide(_order(80), BAR)
    assert (capped.quantity, capped.carry) == (50, 30)
    no_carry = FillModelSettings(max_participation=0.1, carry_unfilled=False).build()
    assert _model(FakeStore(PRINTS), no_carry).decide(_order(80), BAR).carry == 0


def test_a_cap_on_the_average_day_still_holds() -> None:
    bars = FillModelSettings(max_participation=0.1, participation_basis="adv").build()
    quote = BarQuote(**{**BAR.__dict__, "adv": 600.0})
    assert _model(FakeStore(PRINTS), bars).decide(_order(80), quote).quantity == 60


@pytest.mark.parametrize(
    ("order", "price"),
    [
        # met at once: pays what was traded
        (_order(50, kind="limit", limit_price=10.2), 10.0),
        # waits below the market: pays its own price, not the better trade
        (_order(50, kind="limit", limit_price=9.8), 9.8),
        (_order(50, "sell", "limit", limit_price=10.4), 10.4),
        # a stop takes the trade that reached it and what follows
        (_order(50, "sell", "stop", limit_price=9.6), 9.5),
        (_order(50, kind="stop", limit_price=10.4), 10.5),
        (_order(150, kind="stop", limit_price=10.4), (100 * 10.5 + 50 * 9.5) / 150),
    ],
)
def test_limits_and_stops_follow_the_trades(order: Order, price: float) -> None:
    decision = _model(FakeStore(PRINTS)).decide(order, BAR)
    assert decision.quantity == order.quantity
    assert decision.price == pytest.approx(price)


@pytest.mark.parametrize(
    ("order", "reason"),
    [
        (_order(50, kind="limit", limit_price=9.0), "limit_not_reached"),
        (_order(50, "sell", "stop", limit_price=9.0), "stop_not_triggered"),
        (_order(50, kind="stop"), "missing_stop_price"),
    ],
)
def test_an_order_the_trades_never_reach_expires(order: Order, reason: str) -> None:
    decision = _model(FakeStore(PRINTS)).decide(order, BAR)
    assert (decision.quantity, decision.carry, decision.reason) == (0, 0, reason)


def test_only_the_bar_s_own_trades_count() -> None:
    later = [*PRINTS, (60, 99.0, 1_000.0)]
    assert _model(FakeStore(later)).decide(_order(1_000), BAR).quantity == 500


def test_an_order_that_tries_again_names_the_bar_that_filled_it() -> None:
    model = _model(FakeStore(PRINTS))
    order = _order(50, "sell", "limit", limit_price=11.0)
    assert model.decide(order, BAR).quantity == 0
    later = BarQuote(**{**BAR.__dict__, "start": START + timedelta(days=9), "open": 11.2})
    assert model.decide(order, later).quantity > 0
    assert model.source_of("o1") == "bars"


# ---- quotes and bars ----------------------------------------------------------


def test_without_trades_the_last_quote_gives_the_price_and_the_spread() -> None:
    model = _model(FakeStore(quotes=[(-90, 1.0, 2.0), (-10, 9.99, 10.03), (5, 20.0, 21.0)]))
    decision = model.decide(_order(50), BAR)
    assert decision.price == pytest.approx(10.01)
    assert decision.half_spread_bps == pytest.approx(0.02 / 10.01 * 10_000)
    assert model.source_of("o1") == "quotes"


@pytest.mark.parametrize(
    "quote",
    [(-61, 9.99, 10.03), (-1, 10.03, 9.99), (-1, 0.0, 10.0), (1, 9.99, 10.03)],
    ids=["old", "crossed", "no bid", "from later"],
)
def test_a_quote_that_says_nothing_leaves_the_bar(quote: tuple[float, float, float]) -> None:
    model = _model(FakeStore(quotes=[quote]))
    decision = model.decide(_order(50), BAR)
    assert (decision.price, decision.half_spread_bps) == (10.0, None)
    assert model.source_of("o1") == "bars"


def test_a_split_since_they_were_stored_leaves_the_bar() -> None:
    old = [(s, p * 4, z / 4) for s, p, z in PRINTS]
    model = _model(FakeStore(old, quotes=[(-1, 40.0, 40.1)]))
    assert model.decide(_order(50), BAR).price == 10.0
    assert model.source_of("o1") == "bars"


def test_today_and_daily_bars_use_the_bars() -> None:
    """LEAD7: today's trades are the vendor's live prices."""
    assert _model(FakeStore(PRINTS), before=DAY).decide(_order(50), BAR).price == 10.0
    model = _model(FakeStore(PRINTS))
    model.decide(_order(50), BarQuote(open=10.0))
    assert model.source_of("o1") == "bars"


def test_an_order_that_came_too_late_stays_unfilled() -> None:
    bars = FillModelSettings(max_gap_days=1).build()
    late = BarQuote(**{**BAR.__dict__, "gap_days": 3.0})
    assert _model(FakeStore(PRINTS), bars).decide(_order(50), late).reason == "gap"


def test_a_day_is_read_once_and_a_broken_one_leaves_the_bars() -> None:
    store = FakeStore(PRINTS)
    model = _model(store)
    for _ in range(5):
        model.decide(_order(1), BAR)
    assert store.reads == 1

    class Broken(FakeStore):
        def trades(self, ticker: str, start: datetime, end: datetime) -> pd.DataFrame:
            raise OSError("half a file")

    broken = _model(Broken(PRINTS))
    assert broken.decide(_order(50), BAR).price == 10.0


# ---- costs ----------------------------------------------------------------------


def test_a_known_spread_replaces_the_guess() -> None:
    settings = CostModelSettings(default=AssetClassCosts(half_spread_bps=5.0))
    trade = Trade(ticker="A.US", side="buy", quantity=1, price=100.0)
    known = Trade(ticker="A.US", side="buy", quantity=1, price=100.0, quoted_half_spread_bps=1.0)
    assert settings.build().cost(trade).fill_price == pytest.approx(100.05)
    assert settings.build().cost(known).fill_price == pytest.approx(100.01)
    assert FixedCostModel(0.0).cost(known).fill_price == pytest.approx(100.01)
    assert FixedCostModel(5.0).cost(known).fill_price == pytest.approx(100.05)


def test_the_broker_charges_the_quoted_spread_once() -> None:
    store = FakeStore(PRINTS, quotes=[(-1, 9.99, 10.01)])
    broker = SimulatedBroker(
        Portfolio(cash=10_000.0, positions={}),
        cost_model=CostModelSettings(default=AssetClassCosts(half_spread_bps=50.0)).build(),
        fill_model=_model(store),
    )
    broker.set_interval(Interval.MIN_1)
    broker.set_prices(
        {"A.US": 10.0}, START, {"A.US": 500.0}, highs={"A.US": 10.5}, lows={"A.US": 9.5}
    )
    fill = broker.place_order(_order(50), START - timedelta(minutes=1))
    assert fill is not None
    assert fill.price == pytest.approx(10.01)
    assert broker.reference_price("o1") == 10.0


# ---- the counts -------------------------------------------------------------------


def test_the_shares_are_parts_of_all_fills() -> None:
    model = _model(FakeStore(PRINTS))
    broker = SimulatedBroker(Portfolio(cash=10_000.0, positions={}), fill_model=model)
    broker.set_interval(Interval.MIN_1)
    broker.set_prices(
        {"A.US": 10.0, "B.US": 5.0}, START, {}, highs={"A.US": 10.5}, lows={"A.US": 9.5}
    )
    broker.place_order(_order(1))
    broker.place_order(_order(1, ticker="B.US", client_id="o2"))
    found = count_sources(model, broker.fills, ALONE)
    assert (found.trades, found.quotes, found.bars) == (1, 0, 1)
    assert (found.share("trades"), found.share("quotes"), found.share("bars")) == (0.5, 0.0, 0.5)
    assert count_sources(model, [], ALONE).share("trades") is None
