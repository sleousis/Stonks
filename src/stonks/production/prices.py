"""Prices the production tick marks, sells and buys with.

One rule, shared by the real tick and shadow mode: a close older than the
staleness window may still *mark* a holding and *sell* it (the last known
close is the best estimate there is), but it must never fund a *new buy*
(a delisted or failed-ingest ticker would otherwise be bought at a
months-old price).

Prices come out in the major currency unit: a London close the lake keeps
in pence is read in pounds (:mod:`stonks.fx.units`), so decision prices,
limits and sizing match the broker and the cash.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import cast

import pandas as pd

from stonks.core.types import Order
from stonks.features.price_adjustment import volume_against_price
from stonks.frames import columns
from stonks.fx.units import price_scales, quote_scale
from stonks.logging import get_logger
from stonks.store.bars import (
    BarPartitionUnreadable,
    read_without_damaged,
)
from stonks.store.lake import DuckDBLake
from stonks.store.newest_bars import read_newest

_log = get_logger("stonks.production.prices")


@dataclass(frozen=True)
class PriceBook:
    #: Latest close at or before ``as_of`` per ticker: fresh universe
    #: tickers plus every held ticker, however old its close.
    prices: dict[str, float]
    #: Tickers whose close is inside the staleness window (buyable).
    fresh: frozenset[str]
    #: Volume of the bar each price comes from (the cost model's impact
    #: input); tickers whose bar has no volume are absent.
    volumes: dict[str, float] = field(default_factory=dict)
    #: Date of the bar each price comes from.
    bar_dates: dict[str, date] = field(default_factory=dict)
    #: Date of the latest bar of every ticker the lake has a close for,
    #: stale ones included (what a refusal names, REQ-EXEC-MAN-16).
    last_dates: dict[str, date] = field(default_factory=dict)


def load_prices(
    lake: DuckDBLake,
    universe: Sequence[str],
    held: Iterable[str],
    as_of: date,
    *,
    max_staleness_days: int,
) -> PriceBook:
    """Latest closes of ``universe`` and ``held``. A ticker whose newest bar
    file is damaged has no price, so nothing opens it, and the others keep theirs. A
    *held* one raises :class:`BarPartitionUnreadable`: a book valued without
    its holding would be sized, and its loss limits judged, on a wrong total."""
    held_set = set(held)
    tickers = sorted(set(universe) | held_set)
    if not tickers:
        return PriceBook(prices={}, fresh=frozenset())
    oldest = as_of - timedelta(days=max_staleness_days)
    # Latest close per ticker in one grouped query (no N+1 LIMIT-1 queries).
    df, damaged = read_without_damaged(
        lake,
        tickers,
        "1d",
        lambda names: read_newest(
            lake,
            names,
            as_of,
            lambda relation, some: lake.sql(
                f"""
                SELECT ticker, arg_max(close, date) AS close, arg_max(volume, date) AS volume,
                       max(date) AS date
                  FROM {relation}
                 WHERE ticker = ANY(?) AND date <= ?
                 GROUP BY ticker
                """,
                [some, as_of],
            ),
            needs=("close", "volume"),
        ),
    )
    lost = [t for t in damaged if t in held_set]
    if lost:
        raise BarPartitionUnreadable(
            f"the stored prices of {', '.join(lost)} are damaged and the position is held: "
            "the next price update fetches them again"
        )
    prices: dict[str, float] = {}
    volumes: dict[str, float] = {}
    fresh: set[str] = set()
    bar_dates: dict[str, date] = {}
    last_dates: dict[str, date] = {}
    scales = price_scales(lake, tickers)
    for record in df.to_dict("records"):
        ticker = str(record["ticker"])
        bar_date: date = pd.Timestamp(record["date"]).date()  # type: ignore[assignment]
        last_dates[ticker] = bar_date
        is_fresh = bar_date >= oldest
        if is_fresh:
            fresh.add(ticker)
        if is_fresh or ticker in held_set:
            prices[ticker] = float(record["close"]) * scales.get(ticker, 1.0)
            bar_dates[ticker] = bar_date
            if not pd.isna(record["volume"]):
                volumes[ticker] = float(record["volume"])
    return PriceBook(
        prices=prices,
        fresh=frozenset(fresh),
        volumes=volumes,
        bar_dates=bar_dates,
        last_dates=last_dates,
    )


_HISTORY_COLUMNS = ["open", "high", "low", "close", "volume"]


def load_history(
    lake: DuckDBLake,
    tickers: Sequence[str],
    as_of: date,
    *,
    bars: int = 260,
    major_units: bool = True,
) -> dict[str, pd.DataFrame]:
    """The last ``bars`` daily bars at or before ``as_of`` per ticker, in one
    query: a date-indexed frame (oldest first) of adjusted
    ``open, high, low, close, volume``. OHLC are scaled by
    ``adj_close / close`` (raw where either is missing) and volume divided
    by it, so ``close * volume`` is the dollar volume that traded. Tickers without
    bars, or with a damaged bar file, are absent. ``major_units`` (the default)
    reads pence as pounds."""
    if not tickers or bars < 1:
        return {}
    df, _ = read_without_damaged(
        lake,
        sorted(set(tickers)),
        "1d",
        lambda names: read_newest(
            lake,
            names,
            as_of,
            lambda relation, some: lake.sql(
                f"""
                SELECT b.ticker, b.date,
                       b.open, b.high, b.low, b.close, b.adj_close, b.volume, i.currency
                  FROM (
                    SELECT *, row_number() OVER (PARTITION BY ticker ORDER BY date DESC) AS rn
                      FROM {relation}
                     WHERE ticker = ANY(?) AND date <= ?
                  ) b
                  LEFT JOIN instruments i ON i.id = b.ticker
                 WHERE b.rn <= ?
                 ORDER BY b.ticker, b.date
                """,
                [some, as_of, bars],
            ),
            bars=bars,
        ),
    )
    if df.empty:
        return {}
    adjust = (df["adj_close"] / df["close"]).where(df["close"] > 0).fillna(1.0)
    adjust = adjust.where(adjust > 0, 1.0)
    factor = adjust
    if major_units:  # in the same query: no second read per call
        factor = factor * df["currency"].map(quote_scale).astype(float)
    for col in ("open", "high", "low", "close"):
        df[col] = df[col] * factor
    # Volume in the same shares as the adjusted prices: before a past 4:1
    # split the close is a quarter and the volume four times, so close x
    # volume stays the dollar volume that traded (the liquidity rule's
    # input). The pence-to-pounds scale is a price unit, never a share count.
    df["volume"] = volume_against_price(cast(pd.Series, df["volume"]), cast(pd.Series, adjust))
    df["date"] = pd.to_datetime(df["date"])
    return {
        str(ticker): columns(group.set_index("date"), _HISTORY_COLUMNS).rename_axis("date")
        for ticker, group in df.groupby("ticker", sort=True)
    }


def drop_stale_opens(
    orders: Sequence[Order],
    fresh: Collection[str],
    positions: Mapping[str, float] | None = None,
) -> tuple[list[Order], list[str]]:
    """Split off opening orders (buys and short sales) of tickers without a
    fresh close; closes (sells of longs, covers of shorts) always pass, so a
    stale holding can still be exited (BE-11). An order's position effect
    decides; without one the held quantity does (a buy opens unless it
    covers a short, a sell opens only from flat or short). Without
    ``positions`` every buy opens and every sell closes.
    Returns (kept orders, tickers whose opening orders were dropped)."""
    kept: list[Order] = []
    dropped: list[str] = []
    for order in orders:
        if order.ticker not in fresh and _opens(order, positions):
            dropped.append(order.ticker)
            continue
        kept.append(order)
    if dropped:
        _log.info("prices.stale_opens_dropped", tickers=dropped)
    return kept, dropped


#: The old name (buys were the only opening orders before shorts).
drop_stale_buys = drop_stale_opens


def _opens(order: Order, positions: Mapping[str, float] | None) -> bool:
    if order.position_effect is not None:
        return order.position_effect == "open"
    if positions is None:
        return order.side == "buy"
    qty = positions.get(order.ticker, 0.0)
    return qty >= 0 if order.side == "buy" else qty <= 1e-12


def held_tickers(positions: Mapping[str, float]) -> list[str]:
    return [t for t, q in positions.items() if abs(q) > 1e-12]
