"""A futures backtest on real dated contracts (REQ-LEAD-FUT-2).

Signals come from one continuous series per root. Everything else (fills,
marks and rolls) happens on the dated contracts themselves, through the
same :class:`~stonks.futures.paper.FuturesPaperBook` a paper portfolio uses.

**The continuous series is built forward only.** On each session the front
contract is the earliest one that is priceable, not due to roll and has a
price that session (:func:`stonks.futures.roll.next_contract`). The series
moves by the return of the contract that was front the session before,
from that session's price to this one's, so a roll never shows as a jump
and no value is ever adjusted backward. When that contract has no price
this session, the new front's return over the same two sessions is used,
and a session with no price at all is passed over, so a gap in the data
loses no move. A value on a day depends only on prices up to that day, so
adding later sessions or contracts listed later changes no past value and
no past signal (P12).

Each session, in order:

1. the book settles the day's price change of what it holds;
2. contracts that are due roll onto the front contract (roll costs);
3. the target weight decided at the previous session's close fills at
   this session's price (trade costs), sized by full contract value;
4. the signal reads the continuous series up to this session.

Contracts with any field missing get no price (REQ-LEAD-FUT-1) and are
listed in ``refused``. The result keeps trade costs and roll costs on
separate lines.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any, cast

import pandas as pd

from stonks.core.futures import FuturesContract, priceable
from stonks.futures.paper import FuturesFill, FuturesPaperBook, RollAlert, RollOutcome
from stonks.futures.roll import SessionsLeft, next_contract, weekday_sessions
from stonks.futures.settings import FuturesSettings

__all__ = ["FuturesBacktestResult", "Signal", "continuous_series", "run_futures_backtest"]

#: The continuous series up to and including today -> target weight in [-1, 1].
Signal = Callable[[pd.Series], float]


@dataclass(frozen=True)
class FuturesBacktestResult:
    root: str
    equity: pd.Series
    continuous: pd.Series
    #: The contract each session's continuous value came from.
    front: pd.Series
    signals: pd.Series
    fills: list[FuturesFill]
    rolls: list[RollOutcome]
    alerts: list[RollAlert]
    trade_cost: float
    roll_cost: float
    #: Contracts that got no price, with what each one lacks.
    refused: dict[str, tuple[str, ...]] = field(default_factory=dict)

    @property
    def start_value(self) -> float:
        return float(self.equity.iloc[0]) if len(self.equity) else float("nan")

    @property
    def end_value(self) -> float:
        return float(self.equity.iloc[-1]) if len(self.equity) else float("nan")

    def summary(self) -> dict[str, Any]:
        """The result's lines. Gross is before every cost."""
        net = self.end_value - self.start_value
        return {
            "root": self.root,
            "start_value": self.start_value,
            "end_value": self.end_value,
            "gross_pnl": net + self.trade_cost + self.roll_cost,
            "trade_cost": self.trade_cost,
            "roll_cost": self.roll_cost,
            "net_pnl": net,
            "rolls": sum(1 for r in self.rolls if r.status == "rolled"),
            "failed_rolls": sum(1 for r in self.rolls if r.status == "failed"),
            "refused": {k: list(v) for k, v in self.refused.items()},
        }


def _day(stamp: Any) -> date:
    return cast(pd.Timestamp, pd.Timestamp(stamp)).date()


def _row(prices: pd.DataFrame, i: int, symbols: Sequence[str]) -> dict[str, float]:
    values = prices.iloc[i]
    out: dict[str, float] = {}
    for s in symbols:
        try:
            v = float(values.get(s))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            continue
        if math.isfinite(v) and v > 0:
            out[s] = v
    return out


def continuous_series(
    contracts: Sequence[FuturesContract],
    prices: pd.DataFrame,
    *,
    settings: FuturesSettings | None = None,
    sessions_left: SessionsLeft = weekday_sessions,
    base: float = 100.0,
) -> tuple[pd.Series, pd.Series]:
    """``(continuous series, front contract per session)`` built forward
    (module doc). A session with no front contract keeps the last value."""
    cfg = settings or FuturesSettings()
    ok, _ = priceable(contracts)
    if not ok:
        empty = pd.Series(dtype=float, index=prices.index)
        return empty, pd.Series(dtype=object, index=prices.index)
    root = ok[0].root
    symbols = [c.symbol for c in ok]
    values: list[float] = []
    fronts: list[str | None] = []
    level = base
    # The front contract and every price of the last session that had one.
    prev_front: str | None = None
    prev_prices: dict[str, float] = {}
    for i in range(len(prices.index)):
        row = _row(prices, i, symbols)
        front = next_contract(
            ok, root, _day(prices.index[i]), cfg.roll_sessions, row, sessions_left=sessions_left
        )
        symbol = front.symbol if front is not None else None
        if prev_front is not None:
            mover = prev_front if prev_front in row else symbol
            if mover is not None and mover in prev_prices:
                level *= row[mover] / prev_prices[mover]
        values.append(level)
        fronts.append(symbol)
        if symbol is not None or prev_front in row:
            prev_front, prev_prices = symbol, row
    return (
        pd.Series(values, index=prices.index, dtype=float),
        pd.Series(fronts, index=prices.index, dtype=object),
    )


def run_futures_backtest(
    contracts: Sequence[FuturesContract],
    prices: pd.DataFrame,
    signal: Signal,
    *,
    cash: float = 1_000_000.0,
    settings: FuturesSettings | None = None,
    sessions_left: SessionsLeft = weekday_sessions,
    portfolio_id: str | None = None,
) -> FuturesBacktestResult:
    """Backtest ``signal`` on one root's dated ``contracts`` over ``prices``
    (rows: sessions, columns: contract symbols, values: settlement or close
    prices, NaN when a contract did not trade)."""
    cfg = settings or FuturesSettings()
    ok, refused = priceable(contracts)
    roots = {c.root for c in contracts}
    if len(roots) > 1:
        raise ValueError(f"one root per backtest, got {sorted(roots)}")
    root = next(iter(roots)) if roots else ""
    continuous, fronts = continuous_series(ok, prices, settings=cfg, sessions_left=sessions_left)
    book = FuturesPaperBook(
        cash=cash,
        contracts={c.symbol: c for c in ok},
        settings=cfg,
        sessions_left=sessions_left,
        portfolio_id=portfolio_id,
    )
    symbols = [c.symbol for c in ok]
    equity: list[float] = []
    signals: list[float] = []
    rolls: list[RollOutcome] = []
    pending: float | None = None
    for i in range(len(prices.index)):
        day = _day(prices.index[i])
        row = _row(prices, i, symbols)
        book.mark(row)
        rolls.extend(book.roll_due(day, row))
        front_symbol = fronts.iloc[i] if len(fronts) else None
        front = book.contracts.get(front_symbol) if isinstance(front_symbol, str) else None
        if pending is not None and front is not None:
            book.rebalance(day, row, front, pending)
        equity.append(book.equity)
        weight = float(signal(continuous.iloc[: i + 1])) if len(continuous) else 0.0
        weight = 0.0 if not math.isfinite(weight) else max(-1.0, min(1.0, weight))
        signals.append(weight)
        pending = weight
    return FuturesBacktestResult(
        root=root,
        equity=pd.Series(equity, index=prices.index, dtype=float),
        continuous=continuous,
        front=fronts,
        signals=pd.Series(signals, index=prices.index, dtype=float),
        fills=list(book.fills),
        rolls=rolls,
        alerts=list(book.alerts),
        trade_cost=book.trade_cost,
        roll_cost=book.roll_cost,
        refused=refused,
    )


def prices_frame(rows: Mapping[str, Mapping[date, float]]) -> pd.DataFrame:
    """A prices frame from ``{symbol: {day: price}}`` (tests and loaders)."""
    frame = pd.DataFrame({s: pd.Series(v) for s, v in rows.items()})
    frame.index = pd.DatetimeIndex(frame.index)
    return frame.sort_index()
