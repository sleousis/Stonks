"""Point-in-time universe membership for the backtests (RS-05, P14).

Shared by the bar backtester (:mod:`stonks.backtest.engine`) and the
intraday backtest (:mod:`stonks.backtest.intraday`), so both read the same
spans and trade them the same way:

- :func:`load_membership` reads ``universe_membership`` once per run and
  drops the spans whose key holds a later company's bars
  (``stonks.universes.member_series``);
- :func:`members_on` is the set of members on a decision bar's day (a span
  ends on its first day out);
- :func:`enforce_membership` drops buys of names that are not members and
  sells every holding that left (``universe:<bar>:<ticker>:sell``), or in a
  run that allows shorts keeps only closing legs of non-members and covers
  every short that left (``...:cover``).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import date, datetime
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.core.types import Order
from stonks.execution.orders import classify_all
from stonks.logging import get_logger

if TYPE_CHECKING:
    from stonks.universes.member_series import ReusedSpan

_log = get_logger("stonks.backtest.membership")

#: ``ticker -> [(start, end)]``: ``end`` is the first day out, ``None`` open.
MemberSpans = dict[str, list[tuple[date, date | None]]]


def _as_date(value: Any) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return cast(date, pd.Timestamp(value).date())


def load_membership(
    lake: Any,
    universe_id: str | None,
    universe: Sequence[str],
    end: date | datetime,
    reused: Sequence[ReusedSpan] | None = None,
) -> MemberSpans | None:
    """The member spans of ``universe_id`` for the ``universe`` tickers;
    ``None`` when no universe id is set. ``reused`` spans are dropped
    (``None``: found in the lake up to ``end``)."""
    if universe_id is None:
        return None
    spans: MemberSpans = {}
    reader = getattr(lake, "get_universe_membership", None)
    if not callable(reader):
        _log.warning("universe_membership_unavailable", universe_id=universe_id)
        return spans
    frame = cast(pd.DataFrame, reader(universe_id, list(universe)))
    row: Any
    for row in frame.itertuples(index=False):
        stop = None if pd.isna(row.end_date) else _as_date(row.end_date)
        spans.setdefault(str(row.ticker), []).append((_as_date(row.start_date), stop))
    if not spans:
        _log.warning("universe_membership_empty", universe_id=universe_id)
        return spans
    # ``stonks.universes`` imports the ingest and so the config: lazily
    from stonks.universes.member_series import find_reused, without_reused

    if reused is None:
        reused = tuple(find_reused(lake, universe_id, sorted(spans), _as_date(end)))
    if reused:
        _log.warning(
            "universe_membership.reused_ticker",
            universe_id=universe_id,
            tickers=sorted({r.ticker for r in reused}),
        )
        spans = without_reused(spans, reused)
    return spans


def members_on(spans: MemberSpans | None, as_of: date | datetime) -> set[str] | None:
    """The members on ``as_of``'s day; ``None`` when no universe is set."""
    if spans is None:
        return None
    day = as_of.date() if isinstance(as_of, datetime) else as_of
    return {
        ticker
        for ticker, ticker_spans in spans.items()
        if any(start <= day and (end is None or day < end) for start, end in ticker_spans)
    }


def enforce_membership(
    orders: list[Order],
    members: set[str],
    as_of: datetime,
    positions: Mapping[str, float],
    *,
    allow_short: bool = False,
) -> list[Order]:
    """Drop buys of non-members and sell every holding that left (and
    cover every short that left, in a run that allows shorts)."""
    if allow_short:
        return _enforce_long_short(orders, members, as_of, positions)
    kept = [o for o in orders if o.side != "buy" or o.ticker in members]
    selling: dict[str, float] = {}
    for o in kept:
        if o.side == "sell":
            selling[o.ticker] = selling.get(o.ticker, 0.0) + o.quantity
    for ticker, qty in sorted(positions.items()):
        rest = qty - selling.get(ticker, 0.0)
        if ticker in members or rest <= 1e-12:
            continue
        kept.append(
            Order(
                client_id=f"universe:{as_of.isoformat()}:{ticker}:sell",
                ticker=ticker,
                side="sell",
                quantity=rest,
                order_type="market",
                strategy_id="universe",
            )
        )
    return kept


def _enforce_long_short(
    orders: list[Order], members: set[str], as_of: datetime, positions: Mapping[str, float]
) -> list[Order]:
    legs = classify_all(orders, dict(positions))
    kept = [o for o in legs if o.ticker in members or o.position_effect == "close"]
    closing: dict[str, float] = {}
    for o in kept:
        if o.position_effect == "close":
            closing[o.ticker] = closing.get(o.ticker, 0.0) + o.quantity
    for ticker, qty in sorted(positions.items()):
        rest = abs(qty) - closing.get(ticker, 0.0)
        if ticker in members or rest <= 1e-12:
            continue
        side, token = ("sell", "sell") if qty > 0 else ("buy", "cover")
        kept.append(
            Order(
                client_id=f"universe:{as_of.isoformat()}:{ticker}:{token}",
                ticker=ticker,
                side=side,
                quantity=rest,
                order_type="market",
                strategy_id="universe",
                position_effect="close",
            )
        )
    return kept
