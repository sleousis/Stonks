"""The case rule in NautilusTrader's backtest engine (see ``nautilus.py``).

Imported only when the pinned NautilusTrader is installed.
"""
# pyright: reportMissingImports=false

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from nautilus_trader.backtest.config import BacktestEngineConfig
from nautilus_trader.backtest.engine import BacktestEngine
from nautilus_trader.backtest.models import FillModel, FixedFeeModel, LatencyModel
from nautilus_trader.config import LoggingConfig, RiskEngineConfig, StrategyConfig
from nautilus_trader.indicators import SimpleMovingAverage
from nautilus_trader.model.currencies import USD
from nautilus_trader.model.data import Bar, BarType, QuoteTick
from nautilus_trader.model.enums import AccountType, OmsType, OrderSide
from nautilus_trader.model.identifiers import InstrumentId, Symbol, TraderId, Venue
from nautilus_trader.model.instruments import Equity
from nautilus_trader.model.objects import Money, Price, Quantity
from nautilus_trader.persistence.catalog import ParquetDataCatalog
from nautilus_trader.trading.strategy import Strategy

from tools.engine_bench.cases import Case, CostRule
from tools.engine_bench.data import read_bars, stamps, ticker_names
from tools.engine_bench.rule import RuleRun, Trade

VENUE = Venue("BENCH")
#: Decimals of a price. The seeded prices have more, so a price is off by
#: at most 0.000000005, far under the tolerance of the comparison.
DIGITS = 9
SECOND = 1_000_000_000
_DEEP = Quantity.from_int(1_000_000_000)


def _symbol(ticker: str) -> str:
    return ticker.replace(".US", "")


def _instrument(ticker: str) -> Equity:
    return Equity(
        instrument_id=InstrumentId(Symbol(_symbol(ticker)), VENUE),
        raw_symbol=Symbol(_symbol(ticker)),
        currency=USD,
        price_precision=DIGITS,
        price_increment=Price(10**-DIGITS, DIGITS),
        lot_size=Quantity.from_int(1),
        ts_event=0,
        ts_init=0,
    )


def _bar_type(instrument: Equity, case: Case) -> BarType:
    step = "1-DAY" if case.interval == "1d" else "1-MINUTE"
    return BarType.from_str(f"{instrument.id}-{step}-LAST-EXTERNAL")


def _closes_at(opened: np.ndarray, case: Case) -> np.ndarray:
    """When each bar closes: one second before the next one opens, over a
    night or a weekend too, so an order sent at the close is still on its
    way when the next quotes arrive."""
    span = (86_400 if case.interval == "1d" else 60) * SECOND
    return np.append(opened[1:], opened[-1] + span) - SECOND


def write_catalog(case: Case, bars: Path, work: Path) -> None:
    """The shared bars as NautilusTrader's own Parquet catalog. Not timed."""
    catalog = ParquetDataCatalog(str(work / "catalog"))
    for ticker, frame in read_bars(bars).items():
        instrument = _instrument(ticker)
        kind = _bar_type(instrument, case)
        volume = Quantity.from_int(1_000_000)
        ticks: list[Any] = []
        rows: list[Any] = []
        opened = pd.DatetimeIndex(frame["timestamp"]).as_unit("ns").asi8
        for ts, closed, o, h, lo, c in zip(
            opened,
            _closes_at(opened, case),
            frame["open"],
            frame["high"],
            frame["low"],
            frame["close"],
            strict=True,
        ):
            at, end = int(ts), int(closed)
            price = Price(o, DIGITS)
            ticks.append(QuoteTick(instrument.id, price, price, _DEEP, _DEEP, at, at))
            rows.append(
                Bar(
                    kind,
                    price,
                    Price(h, DIGITS),
                    Price(lo, DIGITS),
                    Price(c, DIGITS),
                    volume,
                    end,
                    end,
                )
            )
        catalog.write_data([instrument])
        catalog.write_data(ticks)
        catalog.write_data(rows)


class MovingAverageConfig(StrategyConfig, frozen=True):
    bar_types: tuple[BarType, ...]
    fast: int
    slow: int
    slot: float


class MovingAverageBook(Strategy):
    """Holds a fixed slot of each name while its fast average is above its
    slow one."""

    def __init__(self, config: MovingAverageConfig) -> None:
        super().__init__(config)
        self._books: dict[BarType, tuple[Any, Any]] = {}
        self._held: dict[BarType, int] = {}

    def on_start(self) -> None:
        for kind in self.config.bar_types:
            fast = SimpleMovingAverage(self.config.fast)
            slow = SimpleMovingAverage(self.config.slow)
            self.register_indicator_for_bars(kind, fast)
            self.register_indicator_for_bars(kind, slow)
            self._books[kind] = (fast, slow)
            self._held[kind] = 0
            self.subscribe_bars(kind)

    def on_bar(self, bar: Bar) -> None:
        kind = bar.bar_type
        fast, slow = self._books[kind]
        if not slow.initialized:
            return
        held = self._held[kind]
        if fast.value > slow.value:
            if held == 0:
                quantity = math.floor(self.config.slot / bar.close.as_double())
                if quantity > 0:
                    self._send(kind, OrderSide.BUY, quantity)
                    self._held[kind] = quantity
        elif held > 0:
            self._send(kind, OrderSide.SELL, held)
            self._held[kind] = 0

    def _send(self, kind: BarType, side: OrderSide, quantity: int) -> None:
        self.submit_order(
            self.order_factory.market(kind.instrument_id, side, Quantity.from_int(quantity))
        )


def _trades(engine: BacktestEngine, opened: np.ndarray) -> tuple[Trade, ...]:
    """Every filled order. The venue's clock stands at the event it works
    an order on, which is after all the quotes of a stamp, so a fill is
    dated by the open whose quote it met."""
    out = []
    for order in engine.cache.orders():
        if order.filled_qty.as_double() <= 0:
            continue
        side = "buy" if order.side == OrderSide.BUY else "sell"
        ticker = f"{order.instrument_id.symbol.value}.US"
        bar = int(np.searchsorted(opened, order.ts_last, side="right")) - 1
        at = pd.Timestamp(int(opened[bar])).isoformat()
        out.append(Trade(at, ticker, side, order.filled_qty.as_double()))
    return tuple(sorted(out))


def _final_value(engine: BacktestEngine, last_close: dict[InstrumentId, float]) -> float:
    account = engine.cache.account_for_venue(VENUE)
    cash = account.balance_total(USD).as_double()
    held = (
        p.signed_decimal_qty() * Decimal(str(last_close[p.instrument_id]))
        for p in engine.cache.positions_open()
    )
    return cash + float(sum(held, Decimal(0)))


def run_case(case: Case, work: Path, cost: CostRule) -> list[RuleRun]:
    catalog = ParquetDataCatalog(str(work / "catalog"))
    engine = BacktestEngine(
        BacktestEngineConfig(
            trader_id=TraderId("BENCH-001"),
            logging=LoggingConfig(bypass_logging=True),
            # the rule has no order rate, and Stonks' engine applies none
            risk_engine=RiskEngineConfig(bypass=True),
            run_analysis=False,
        )
    )
    engine.add_venue(
        venue=VENUE,
        oms_type=OmsType.NETTING,
        account_type=AccountType.CASH,
        base_currency=USD,
        starting_balances=[Money(case.capital, USD)],
        fill_model=FillModel(),
        fee_model=FixedFeeModel(Money(cost.fee_per_order, USD)),
        latency_model=LatencyModel(base_latency_nanos=SECOND + 1),
        bar_execution=False,
    )
    instruments = [_instrument(t) for t in ticker_names(case.tickers)]
    kinds = tuple(_bar_type(i, case) for i in instruments)
    opened = stamps(case).as_unit("ns").asi8
    last_close: dict[InstrumentId, float] = {}
    try:
        for instrument, kind in zip(instruments, kinds, strict=True):
            engine.add_instrument(instrument)
            rows = catalog.bars(bar_types=[str(kind)])
            last_close[instrument.id] = rows[-1].close.as_double()
            engine.add_data(catalog.quote_ticks(instrument_ids=[str(instrument.id)]), sort=False)
            engine.add_data(rows, sort=False)
        engine.sort_data()
        out: list[RuleRun] = []
        for trial, (fast, slow) in enumerate(case.trial_params()):
            if trial:
                engine.reset()
                engine.clear_strategies()
            engine.add_strategy(
                MovingAverageBook(
                    MovingAverageConfig(
                        strategy_id=f"MA-{trial:04d}",
                        bar_types=kinds,
                        fast=fast,
                        slow=slow,
                        slot=case.slot,
                    )
                )
            )
            engine.run()
            out.append(RuleRun(_trades(engine, opened), _final_value(engine, last_close)))
        return out
    finally:
        engine.dispose()
