"""The return of each strategy one portfolio follows (REQ-LEAD-GAP-7).

Reads the strategy's share of each holding per trading day
(``position_attribution``) and the daily closes, and works out the
time-weighted return, the yearly return, the Sharpe ratio and the worst
drop per strategy (:mod:`stonks.insights.strategy_returns`).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from stonks.app.context import AppContext
from stonks.insights.strategy_returns import performance, sleeve_returns
from stonks.store.state import SqliteState


class StrategyReturnView(BaseModel):
    strategy_id: str
    #: The day before the first return, and the last day.
    first: date | None
    last: date | None
    sessions: int
    #: Time-weighted return over the range (0.08 = +8%).
    twr: float | None
    #: Per year, only over a year or more.
    yearly: float | None
    sharpe: float | None
    #: The worst fall from a peak (-0.1 = 10% down).
    worst_drop: float | None


class StrategyReturnsView(BaseModel):
    portfolio_id: str
    strategies: list[StrategyReturnView]
    notes: list[str]


#: What the numbers leave out, shown with them.
NOTE = (
    "Each strategy's return follows what it held from one close to the next. "
    "Trading costs and the price a trade got during the day count in the "
    "portfolio's own return only."
)


def _holdings(
    state: SqliteState, portfolio_id: str, since: date | None
) -> tuple[list[date], dict[str, dict[date, dict[str, float]]]]:
    """The portfolio's trading days and, per strategy and day, what the
    strategy held (quantity times share). A day it held nothing is empty."""
    params: list[Any] = [portfolio_id]
    where = "portfolio_id = ? AND as_of IS NOT NULL"
    if since is not None:
        where += " AND as_of >= ?"
        params.append(since.isoformat())
    days = [
        date.fromisoformat(str(r["as_of"])[:10])
        for r in state.sql(
            f"SELECT DISTINCT as_of FROM portfolio_snapshots WHERE {where} ORDER BY as_of", params
        )
    ]
    exists = state.sql(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'position_attribution'"
    )
    out: dict[str, dict[date, dict[str, float]]] = {}
    if not exists or not days:
        return days, out
    rows = state.sql(
        "SELECT as_of, strategy_id, ticker, quantity, weight_share FROM position_attribution"
        " WHERE portfolio_id = ? AND as_of >= ? ORDER BY as_of",
        [portfolio_id, days[0].isoformat()],
    )
    for r in rows:
        held = float(r["quantity"]) * float(r["weight_share"])
        day = date.fromisoformat(str(r["as_of"])[:10])
        book = out.setdefault(str(r["strategy_id"]), {}).setdefault(day, {})
        book[str(r["ticker"])] = book.get(str(r["ticker"]), 0.0) + held
    return days, out


def per_strategy(
    days: Sequence[date],
    holdings: Mapping[str, Mapping[date, Mapping[str, float]]],
    closes: Mapping[str, Mapping[date, float]],
) -> list[StrategyReturnView]:
    out: list[StrategyReturnView] = []
    for strategy_id in sorted(holdings):
        by_day = holdings[strategy_id]
        first_held = min(by_day)
        series = {d: dict(by_day.get(d, {})) for d in days if d >= first_held}
        result = performance(sleeve_returns(series, closes), start=first_held)
        out.append(
            StrategyReturnView(
                strategy_id=strategy_id,
                first=result.first,
                last=result.last,
                sessions=result.sessions,
                twr=result.twr,
                yearly=result.yearly,
                sharpe=result.sharpe,
                worst_drop=result.worst_drop,
            )
        )
    return out


def _day(raw: Any) -> date:
    if isinstance(raw, datetime):  # a pandas Timestamp is one too
        return raw.date()
    return raw if isinstance(raw, date) else date.fromisoformat(str(raw)[:10])


class StrategyReturnsService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def returns(self, portfolio_id: str, *, since: date | None = None) -> StrategyReturnsView:
        with self._ctx.state() as state:
            days, holdings = _holdings(state, portfolio_id, since)
        tickers = sorted({t for book in holdings.values() for day in book.values() for t in day})
        closes = self._closes(tickers, days) if tickers else {}
        return StrategyReturnsView(
            portfolio_id=portfolio_id,
            strategies=per_strategy(days, holdings, closes),
            notes=[NOTE],
        )

    def _closes(self, tickers: Sequence[str], days: Sequence[date]) -> dict[str, dict[date, float]]:
        """Raw daily closes in the major currency unit, as the book's
        values are."""
        from stonks.fx.units import price_scales
        from stonks.store.bars import prices_relation

        out: dict[str, dict[date, float]] = {}
        with self._ctx.lake() as lake:
            df = lake.sql(
                "SELECT ticker, date, close"
                f" FROM {prices_relation(lake, tickers)}"
                " WHERE ticker = ANY(?) AND date >= ? AND date <= ?",
                [list(tickers), min(days), max(days)],
            )
            scales = price_scales(lake, tickers)
        for ticker, raw, close in zip(df["ticker"], df["date"], df["close"], strict=True):
            if close:
                scale = scales.get(str(ticker), 1.0)
                out.setdefault(str(ticker), {})[_day(raw)] = float(close) * scale
        return out
