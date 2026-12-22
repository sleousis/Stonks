"""The pre-open gap check of the submit window (roadmap 19.14,
``docs/design/live-trading.md`` section 4).

A live book decides after the close and its tickets go out before the next
open. The price may move overnight. Just before sending, the submit window
reads the latest pre-open quote of every opening order and holds the order
when the price moved beyond the band since the decision:

- the limit is ``price_band.max_gap_pct``, else ``price_band.band_pct``.
  With the band off the check is off;
- an opening order with no broker quote is measured against the freshest
  lake bar of its ticker (eToro and Alpaca give no pre-open quotes). Each
  run that does so leaves an audit row, and the stage gate warns that the
  check there is weaker than a live quote. With no bar either, it is held
  (its move is unknown);
- an order with no decision price is not measured (the band at the tick
  already collared it);
- a closing order is never held (P28);
- a held order is measured again, with a fresh quote, each time the submit
  job runs before the deadline (REQ-EXEC-TKT-8).

A delayed quote counts: before the open it is the best view there is.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from typing import Any

from stonks.core.interval import Interval
from stonks.core.types import Order
from stonks.execution.brokers.base import Quote
from stonks.logging import get_logger
from stonks.production.rules.price_band import PriceBandSettings

__all__ = [
    "PREOPEN_FROM_LAKE_ACTION",
    "LakeQuotes",
    "gap_limit",
    "is_opening",
    "lake_bar_quotes",
    "lake_quote_reader",
    "preopen_holds",
]

_log = get_logger("stonks.production.live.gap")

#: The audit action of a submit run that measured a gap against lake bars
#: because the broker gave no quote. The stage gate report reads them.
PREOPEN_FROM_LAKE_ACTION = "submit.preopen_from_lake"

#: The bar intervals a gap is measured from: a week's bar says nothing
#: about last night.
_UP_TO_A_DAY = [
    i.code
    for i in (*Interval.STANDARD, Interval.MIN_15, Interval.MIN_30)
    if i.seconds <= Interval.DAY_1.seconds
]

#: The freshest lake bar at or before a time of each ticker asked for, as
#: a delayed quote.
LakeQuotes = Callable[[Sequence[str], datetime], Mapping[str, Quote]]


def gap_limit(band: PriceBandSettings | None) -> float | None:
    """The largest move since the decision an opening order may take, or
    ``None`` when the band is off."""
    if band is None or not band.active:
        return None
    return band.max_gap_pct if band.max_gap_pct is not None else band.band_pct


def is_opening(order: Order) -> bool:
    """A buy, or a short sale. A sell of a long and a cover are closes."""
    if order.position_effect is not None:
        return order.position_effect == "open"
    return order.side == "buy"


def preopen_holds(
    orders: Sequence[Order], quotes: Mapping[str, Quote], limit: float | None
) -> dict[str, str]:
    """The client ids to hold, each with its reason."""
    if limit is None:
        return {}
    holds: dict[str, str] = {}
    for order in orders:
        if not is_opening(order):
            continue
        decided = order.decision_price
        if decided is None or not decided > 0:
            continue
        quote = quotes.get(order.ticker)
        now = quote.reference if quote is not None else None
        if now is None or not now > 0:
            holds[order.client_id] = "no pre-open quote, so the move since the decision is unknown"
            continue
        gap = abs(now / decided - 1.0)
        if gap > limit:
            holds[order.client_id] = f"price moved {gap:.2%} since the decision (limit {limit:.2%})"
    return holds


def lake_bar_quotes(lake: Any, tickers: Sequence[str], until: datetime) -> dict[str, Quote]:
    """The freshest stored bar of each ticker at or before ``until``, daily
    or finer, as a delayed quote at its close, in the units of the decision
    price (pence read as pounds). A daily bar counts from the end of its
    day, so its close wins over the same session's intraday bars. A ticker
    with no bar is left out."""
    from stonks.fx.units import price_scales
    from stonks.store.bars import bars_relation

    wanted = sorted({t for t in tickers if t})
    if not wanted:
        return {}
    df = lake.sql(
        f"""
        SELECT ticker, arg_max(timestamp, known) AS at, arg_max(close, known) AS close
          FROM (
            SELECT ticker, timestamp, close,
                   timestamp + CASE WHEN interval = '1d' THEN INTERVAL 1 DAY
                                    ELSE INTERVAL 0 DAY END AS known
              FROM {bars_relation(lake, wanted)}
             WHERE ticker = ANY(?) AND interval = ANY(?) AND close > 0 AND timestamp <= ?
          )
         GROUP BY ticker
        """,
        [wanted, _UP_TO_A_DAY, _naive_utc(until)],
    )
    scales = price_scales(lake, wanted)
    out: dict[str, Quote] = {}
    for r in df.to_dict("records"):
        at = r["at"]
        when = at.to_pydatetime() if hasattr(at, "to_pydatetime") else at
        if isinstance(when, datetime) and when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        ticker = str(r["ticker"])
        last = float(r["close"]) * scales.get(ticker, 1.0)
        out[ticker] = Quote(ticker=ticker, last=last, bid=None, ask=None, as_of=when, delayed=True)
    return out


def lake_quote_reader(open_lake: Callable[[], AbstractContextManager[Any]]) -> LakeQuotes:
    """:func:`lake_bar_quotes` over a lake opened only when asked. Never
    raises: a lake that cannot be read gives no quotes, so the orders wait
    as they would with no quote at all."""

    def read(tickers: Sequence[str], until: datetime) -> Mapping[str, Quote]:
        if not tickers:
            return {}
        try:
            with open_lake() as lake:
                return lake_bar_quotes(lake, tickers, until)
        except Exception as exc:
            _log.warning("gap.lake_quotes_failed", error=str(exc))
            return {}

    return read


def _naive_utc(when: datetime) -> datetime:
    """Bar timestamps are stored as naive UTC."""
    return when.astimezone(UTC).replace(tzinfo=None) if when.tzinfo is not None else when
