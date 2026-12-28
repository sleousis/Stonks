"""What a production book paid for each position it holds, from its fills.

A stop needs the price of the real buy, and a trading run starts with no
memory of the days before. The ledger has it: :func:`book_entries` replays a
book's fills by the one rule of :mod:`stonks.core.entries`, and the caller
puts the result on ``Portfolio.entries`` just before a strategy decides. The
daily run, the model books and the intraday engine all read it here.

- **Splits** come from the lake and apply only once the bar a price comes
  from is on or after the ex-date, so the price paid and the price now are
  always in the same shares.
- **Units.** Fills are in the major currency unit (pounds). ``unit`` tells
  the strategy what one stored close is in it, so a pence quote compares.
- **A held position no fill explains** (it came from elsewhere, or its
  history was lost) keeps an entry with no price. The strategy says so and
  falls back on its signal. :func:`unknown_entries` names them.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import date, datetime
from typing import Any

from stonks.core.corporate_actions import CorporateActions, Split
from stonks.core.entries import EntryFill, PositionEntry, naive_utc, replay_fills
from stonks.core.timeutil import as_datetime
from stonks.core.types import Fill
from stonks.fx.units import price_scales
from stonks.production.corporate_actions import load_corporate_actions
from stonks.production.ledger import ledger_columns, ledger_filter
from stonks.store.bars import prices_relation
from stonks.store.fills import AS_TRADED
from stonks.store.state import SqliteState


def ledger_entry_fills(state: SqliteState, portfolio_id: str | None) -> list[EntryFill]:
    """Every fill of ``portfolio_id`` in the shares it traded, oldest first,
    a person's own orders marked (``None``: the only book of a database from
    before portfolios)."""
    where, params = ledger_filter(state, "fills", portfolio_id, alias="f")
    origin = "o.origin" if "origin" in ledger_columns(state, "orders") else "'strategy'"
    # a database from before the column never moved a fill through a split
    moved = "split_factor" in ledger_columns(state, "fills")
    traded = AS_TRADED if moved else "f.quantity, f.price"
    from stonks.production.live.practice import own_fills  # the live package imports us

    rows = state.sql(
        f"SELECT f.ticker, o.side, {traded}, f.filled_at, {origin} AS origin"
        " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        f" WHERE {where}{own_fills(state, portfolio_id)} ORDER BY f.id",
        params,
    )
    fills = [
        EntryFill(
            ticker=str(r["ticker"]),
            quantity=float(r["quantity"]) * (1.0 if r["side"] == "buy" else -1.0),
            price=float(r["price"]),
            at=naive_utc(datetime.fromisoformat(str(r["filled_at"]))),
            by_hand=r["origin"] == "manual",
        )
        for r in rows
    ]
    return sorted(fills, key=lambda f: f.at)


def as_entry_fill(fill: Fill) -> EntryFill:
    """A fill of this run, not in the ledger yet."""
    return EntryFill(fill.ticker, fill.signed_quantity, fill.price, naive_utc(fill.filled_at))


def book_entries(
    lake: Any,
    fills: Iterable[EntryFill],
    positions: Mapping[str, float],
    as_of: date,
    *,
    bar_dates: Mapping[str, date] | None = None,
    actions: CorporateActions | None = None,
    split_shares: bool = True,
) -> dict[str, PositionEntry]:
    """How each of ``positions`` was bought, from the book's ``fills``
    (oldest first). ``bar_dates``: the day of the bar each price comes from
    (default: each ticker's last daily bar on or before ``as_of``).
    ``actions``: their splits when already read. ``split_shares`` is off for
    a book whose share counts do not follow splits."""
    held = sorted(t for t, q in positions.items() if q != 0)
    if not held:
        return {}
    days = _bar_dates(lake, held, as_of) if bar_dates is None else bar_dates
    events = load_corporate_actions(lake, held) if actions is None else actions
    splits = [
        event
        for ticker in held
        for event in events.for_ticker(ticker)
        if isinstance(event, Split) and event.ex_date <= days.get(ticker, date.min)
    ]
    wanted = set(held)
    lots = replay_fills((f for f in fills if f.ticker in wanted), splits, split_shares=split_shares)
    return lots.entries(positions, price_scales(lake, held))


def unknown_entries(entries: Mapping[str, PositionEntry]) -> list[str]:
    """The held tickers no fill explains."""
    return sorted(t for t, e in entries.items() if e.price is None)


def _bar_dates(lake: Any, tickers: list[str], as_of: date) -> dict[str, date]:
    frame = lake.sql(
        f"SELECT ticker, max(date) AS day FROM {prices_relation(lake, tickers)}"
        " WHERE ticker = ANY(?) AND date <= ? GROUP BY ticker",
        [tickers, as_of],
    )
    return {str(r["ticker"]): as_datetime(r["day"]).date() for r in frame.to_dict("records")}
