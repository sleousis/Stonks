"""Round trips of a paper or live book, built from its fills (roadmap 23.3).

The pairing is the backtest's (:func:`stonks.backtest.trades.build_round_trips`):
FIFO per ticker, long and short lots, splits and dividends applied, one
round trip per (lot, closing fill). The journal adds what a person reviews:

- **Trade and leg.** A trade is one opening fill (a lot) and its id is that
  fill's id. Each closing fill of the lot is a leg (``"<trade>.<n>"``), and
  what is still held is the last, open, leg.
- **Sleeve.** A lot belongs to the strategy whose order opened it, or to
  ``manual`` for a person's own orders, so manual trades stay apart. A fill
  closes its own sleeve's lots first, then the oldest of any other.
- **Holding time** in days, from the entry fill to the exit fill (or now).
- **Excursions.** The worst (MAE) and best (MFE) move from the entry over
  the daily bars from the entry day to the exit day, bounded by zero. With
  daily bars the entry day's whole range counts.
- **R multiple.** P&L over the money at risk at the initial stop, when a
  :mod:`stop source <stonks.journal.stops>` finds one on the right side of
  the entry. ``mae_r`` is the worst excursion in the same unit.
- **Exit efficiency.** Where the exit sits in the range the trade saw, from
  0 (the worst price) to 1 (the best): ``(move - MAE) / (MFE - MAE)``.
- **Exit trigger.** ``stop`` for a stop order, else the exit order's
  recorded trigger (``signal``, ``exit_no_pick``, ``risk_rule``,
  ``manual``), else ``manual`` for a person's order, else ``halt`` for a
  flatten order or ``risk_rule`` for a rule's own order or one with no
  strategy. A halt or rule exit never reads as by hand (REQ-BOOKS-INT-3).

- **Outside trades.** Trades a broker sync or a CSV import brought
  (:mod:`stonks.connections.outside_trades`) pair with Stonks' fills under
  the same rules. They are a person's own trades, so their sleeve is
  ``manual``, and ``source`` says where each came from. Their id is the
  activity id plus ``ACTIVITY_ID_BASE``, so it never meets a fill id and a
  review stays on its trade (REQ-BOOKS-JRN-23). Shares only a holdings
  export explains open with an id from ``HOLDING_ID_BASE`` on
  (REQ-BOOKS-JRN-28).
- **Bar coverage.** Excursions need a daily bar on the entry day, on the
  last day (the exit day, or the latest close of an open leg, at most
  ``MAX_BAR_GAP_DAYS`` before now) and no longer gap between. Otherwise MAE,
  MFE and efficiency stay empty and ``excursions_missing`` says why
  (REQ-BOOKS-JRN-25). An open leg is marked at the latest close and carries
  that close's day (REQ-BOOKS-JRN-26).

- **Options** (REQ-ADV-OPTLIVE-19). A contract's prices are per share and
  its P&L counts the multiplier. One that was assigned or exercised made no
  P&L of its own: its premium moves into the entry or exit price of the
  shares it delivered, and the leg says how much (``premium_to_shares``).

Money is in the instrument's own currency; the service converts it.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from functools import cached_property
from typing import TYPE_CHECKING, Any, Literal

import pandas as pd

from stonks.backtest.corporate_actions import CorporateActionRecord
from stonks.backtest.trades import Excursions, RoundTrip, TradeSide, build_round_trips
from stonks.connections.outside_trades import HOLDING_ID_BASE, opening_holdings, outside_trades
from stonks.core.give_way import give_way
from stonks.core.instruments import InstrumentBook
from stonks.core.types import Fill, OrderSide
from stonks.journal.stops import FoundStop, StopSource, find_stop
from stonks.production.live.practice import own_fills
from stonks.store.fills import AS_TRADED

if TYPE_CHECKING:
    from stonks.fx import FxRates
    from stonks.store.state import SqliteState

Origin = Literal["strategy", "manual"]
#: Where a fill came from: Stonks' own order, a broker sync or a CSV import.
Source = Literal["stonks", "broker", "import"]
#: Why a leg has no excursions: no daily bar from its entry day to its exit day
#: (the ticker may have others), or a hole in them.
ExcursionsMissing = Literal["no_bars", "partial_bars", "other_currency"]
#: The longest stretch without a daily bar that is still a market break: a
#: weekend with a holiday on each side (Thursday to Tuesday at Easter).
MAX_BAR_GAP_DAYS = 5
#: The sleeve of a person's own orders.
MANUAL = "manual"
#: The sleeve of a strategy order that names no strategy.
UNATTRIBUTED = "unattributed"
STOP_TYPES = frozenset({"stop", "stop_limit"})


@dataclass(frozen=True)
class LedgerFill:
    fill_id: int
    client_id: str
    ticker: str
    side: OrderSide
    quantity: float
    price: float
    fee: float
    filled_at: datetime
    strategy_id: str | None
    origin: Origin = "strategy"
    source: Source = "stonks"
    #: The currency the source reported price and fee in. ``None`` means
    #: the instrument's own.
    currency: str | None = None


@dataclass(frozen=True)
class LedgerOrder:
    client_id: str
    ticker: str
    side: OrderSide
    order_type: str
    stop_price: float | None
    protective: bool
    context: Mapping[str, Any]
    created_at: datetime
    origin: Origin = "strategy"


@dataclass(frozen=True)
class Ledger:
    """One book's fills, oldest first, its orders by client id, and the
    corporate actions applied to it."""

    fills: tuple[LedgerFill, ...]
    orders: Mapping[str, LedgerOrder] = field(default_factory=dict[str, LedgerOrder])
    corporate_actions: tuple[CorporateActionRecord, ...] = ()
    #: Fills that took an assigned or exercised option off the book, to the
    #: stock fill each settled into.
    settlements: Mapping[int, int] = field(default_factory=dict[int, int])

    @cached_property
    def stop_orders(self) -> tuple[LedgerOrder, ...]:
        return tuple(o for o in self.orders.values() if o.order_type in STOP_TYPES)


@dataclass(frozen=True)
class JournalTrade:
    """One leg of a trade: a lot from its entry to one exit, or still open."""

    leg_id: str
    trade_id: int
    ticker: str
    side: TradeSide
    sleeve: str
    origin: Origin
    entry_client_id: str
    exit_client_id: str | None
    entry_at: datetime
    exit_at: datetime | None
    quantity: float
    entry_price: float
    #: The exit fill's price, or the latest close for an open leg.
    exit_price: float
    is_open: bool
    holding_days: float
    pnl: float
    return_pct: float
    fees: float
    dividends: float
    mae_pct: float | None
    mfe_pct: float | None
    exit_efficiency: float | None
    exit_trigger: str | None
    stop_price: float | None
    stop_source: str | None
    target_price: float | None
    risk_amount: float | None
    r_multiple: float | None
    mae_r: float | None
    source: Source = "stonks"
    #: The opening fill's own currency when its source reported one.
    currency: str | None = None
    #: The day of the close an open leg is marked at. ``None`` when closed
    #: or when no close is stored (then it is marked at the last fill).
    mark_date: date | None = None
    excursions_missing: ExcursionsMissing | None = None
    #: Units per contract: 1 for a stock, 100 for a standard option. Prices
    #: are per unit, money counts it.
    multiplier: float = 1.0
    #: An assigned or exercised option leg: the premium that moved into the
    #: shares (positive: received, negative: paid). Its own P&L is then 0.
    premium_to_shares: float | None = None

    @property
    def is_result(self) -> bool:
        """The leg closed with a P&L of its own (an option that became
        shares did not: the shares carry its premium)."""
        return not self.is_open and self.premium_to_shares is None


def build_trades(
    ledger: Ledger,
    *,
    bars: pd.DataFrame | None,
    now: datetime,
    marks: Mapping[str, float] | None = None,
    mark_days: Mapping[str, date] | None = None,
    stop_sources: list[StopSource] | None = None,
) -> list[JournalTrade]:
    """Every leg of ``ledger``: closed legs by exit, then open legs by entry.

    ``bars`` has columns ``ticker, timestamp, high, low, close`` (daily) and
    feeds the excursions and the open-leg mark. ``marks`` (per share, with
    their ``mark_days``) wins over it: an option has no bars."""
    fills = [f for f in ledger.fills if f.quantity > 0]
    if not fills:
        return []
    book = InstrumentBook()
    units = {t: book.multiplier(t) for t in {f.ticker for f in fills}}
    premiums = _settled_premiums(ledger, fills, units)
    into_shares: dict[int, float] = {}
    for option_fill, (_, received) in premiums.items():
        stock_fill = ledger.settlements[option_fill]
        into_shares[stock_fill] = into_shares.get(stock_fill, 0.0) + received
    rows: dict[int, LedgerFill] = {}
    core: list[Fill] = []
    for row in fills:
        give_way()
        # an option leaves with the contracts the book held, never more
        quantity = premiums[row.fill_id][0] if row.fill_id in premiums else row.quantity
        if quantity <= 0:
            continue
        # a premium received lowers what bought shares cost and raises what
        # sold shares brought in
        received = into_shares.get(row.fill_id, 0.0) / row.quantity
        price = row.price * units[row.ticker]
        fill = replace(
            _core_fill(row, 1.0),
            quantity=quantity,
            price=price - received if row.side == "buy" else price + received,
        )
        rows[id(fill)] = row
        core.append(fill)
    excursions = Excursions(bars)
    last_marks = {t: p * units.get(t, 1.0) for t, p in (marks or {}).items()}
    mark_dates: dict[str, date] = dict(mark_days or {})
    for ticker in {f.ticker for f in fills} - set(last_marks):
        close, close_at = excursions.last_close(ticker), excursions.last_ts(ticker)
        if close is not None and close_at is not None:
            last_marks[ticker] = close
            mark_dates[ticker] = close_at.date()
    trips = build_round_trips(
        core,
        timeline=[now],
        corporate_actions=ledger.corporate_actions,
        marks=last_marks,
        key_of=lambda f: sleeve_of(rows[id(f)]),
        ref_of=lambda f: str(rows[id(f)].fill_id),
    )
    by_id = {r.fill_id: r for r in fills}
    splits: dict[str, list[tuple[datetime, float]]] = {}
    for action in ledger.corporate_actions:
        if action.kind == "split":
            splits.setdefault(action.ticker, []).append((_utc(action.timestamp), action.value))
    sources = stop_sources
    legs: dict[int, int] = {}
    out: list[JournalTrade] = []
    for trip in trips:
        give_way()
        entry = by_id[int(trip.entry_ref)]
        exit_row = by_id[int(trip.exit_ref)] if trip.exit_ref else None
        legs[entry.fill_id] = legs.get(entry.fill_id, 0) + 1
        out.append(
            _leg(
                trip,
                entry,
                exit_row,
                leg=legs[entry.fill_id],
                ledger=ledger,
                excursions=excursions,
                splits=splits.get(trip.ticker, []),
                now=now,
                sources=sources,
                mark_date=mark_dates.get(trip.ticker) if trip.is_open else None,
                multiplier=units[trip.ticker],
                settled=exit_row is not None and exit_row.fill_id in premiums,
            )
        )
    return out


def _core_fill(row: LedgerFill, multiplier: float) -> Fill:
    return Fill(
        order_client_id=row.client_id,
        ticker=row.ticker,
        quantity=row.quantity,
        price=row.price * multiplier,
        fee=row.fee,
        filled_at=row.filled_at,
        side=row.side,
    )


def _settled_premiums(
    ledger: Ledger, fills: Sequence[LedgerFill], units: Mapping[str, float]
) -> dict[int, tuple[float, float]]:
    """Per fill that took an assigned or exercised option off the book: the
    contracts it closed and the net premium received for them, fees off
    (negative: paid). The option closes at 0, so that is the P&L of the
    round trips it closes."""
    settles = {f.fill_id for f in fills if f.fill_id in ledger.settlements}
    if not settles:
        return {}
    tickers = {f.ticker for f in fills if f.fill_id in settles}
    rows: dict[int, LedgerFill] = {}
    core: list[Fill] = []
    for row in fills:
        if row.ticker in tickers:
            fill = _core_fill(row, units[row.ticker])
            rows[id(fill)] = row
            core.append(fill)
    out = dict.fromkeys(settles, (0.0, 0.0))
    for trip in build_round_trips(
        core,
        key_of=lambda f: sleeve_of(rows[id(f)]),
        ref_of=lambda f: str(rows[id(f)].fill_id),
    ):
        if trip.exit_ref and int(trip.exit_ref) in settles:
            qty, received = out[int(trip.exit_ref)]
            out[int(trip.exit_ref)] = (qty + trip.qty, received + trip.pnl)
    return out


def sleeve_of(row: LedgerFill) -> str:
    if row.origin == "manual":
        return MANUAL
    return row.strategy_id or UNATTRIBUTED


def _leg(
    trip: RoundTrip,
    entry: LedgerFill,
    exit_row: LedgerFill | None,
    *,
    leg: int,
    ledger: Ledger,
    excursions: Excursions,
    splits: Sequence[tuple[datetime, float]],
    now: datetime,
    sources: list[StopSource] | None,
    mark_date: date | None,
    multiplier: float = 1.0,
    settled: bool = False,
) -> JournalTrade:
    direction = 1 if trip.side == "long" else -1
    entry_price = trip.entry_px / multiplier
    entry_at = _utc(trip.entry_ts)
    exit_at = None if trip.is_open else _utc(trip.exit_ts)
    until = exit_at or now
    start = datetime.combine(entry_at.date(), time.min, UTC)
    end = datetime.combine(until.date(), time.max, UTC)
    missing = _coverage(excursions.day_span(trip.ticker, start, end), entry_at, exit_at, now)
    mae, mfe = (None, None)
    if missing is None:
        mae, mfe = excursions.mae_mfe(
            trip.ticker, start, end, trip.entry_px, splits, direction=direction
        )
    efficiency = None
    if not trip.is_open and mae is not None and mfe is not None and mfe > mae:
        move = direction * (trip.exit_px / trip.entry_px - 1.0)
        efficiency = min(1.0, max(0.0, (move - mae) / (mfe - mae)))
    entry_order = ledger.orders.get(entry.client_id)
    found = find_stop(entry_order, ledger, sources) if entry_order is not None else None
    stop, target, source = _adjusted(found, splits, entry_at, until)
    risk_per_share = direction * (entry_price - stop) if stop is not None else None
    if risk_per_share is not None and risk_per_share <= 0:
        stop, target, source, risk_per_share = None, None, None, None
    risk = risk_per_share * trip.qty * multiplier if risk_per_share is not None else None
    return JournalTrade(
        leg_id=f"{entry.fill_id}.{leg}",
        trade_id=entry.fill_id,
        ticker=trip.ticker,
        side=trip.side,
        sleeve=trip.strategy_key,
        origin=entry.origin,
        entry_client_id=entry.client_id,
        exit_client_id=exit_row.client_id if exit_row is not None else None,
        entry_at=entry_at,
        exit_at=exit_at,
        quantity=trip.qty,
        entry_price=entry_price,
        exit_price=trip.exit_px / multiplier,
        is_open=trip.is_open,
        holding_days=max((until - entry_at).total_seconds(), 0.0) / 86400.0,
        pnl=0.0 if settled else trip.pnl,
        return_pct=0.0 if settled else trip.return_pct,
        fees=trip.fees,
        dividends=trip.dividends,
        mae_pct=mae,
        mfe_pct=mfe,
        exit_efficiency=efficiency,
        exit_trigger=_exit_trigger(ledger, exit_row),
        stop_price=stop,
        stop_source=source,
        target_price=target,
        risk_amount=risk,
        r_multiple=trip.pnl / risk if risk and not settled else None,
        mae_r=(mae * entry_price / risk_per_share) if mae is not None and risk_per_share else None,
        source=entry.source,
        currency=entry.currency,
        mark_date=mark_date,
        excursions_missing=missing,
        multiplier=multiplier,
        premium_to_shares=trip.pnl if settled else None,
    )


def _coverage(
    span: tuple[date, date, int] | None,
    entry_at: datetime,
    exit_at: datetime | None,
    now: datetime,
) -> ExcursionsMissing | None:
    """Why the bars from entry to exit (or now) cannot give excursions, or
    ``None`` when they cover the whole life of the leg. ``span`` is the
    first and last bar day and the widest gap between bars
    (:meth:`Excursions.day_span`)."""
    if span is None:
        return "no_bars"
    first, last_bar, widest = span
    last = exit_at.date() if exit_at is not None else now.date()
    if first != entry_at.date():
        return "partial_bars"
    if exit_at is not None and last_bar != last:
        return "partial_bars"
    if widest > MAX_BAR_GAP_DAYS or (last - last_bar).days > MAX_BAR_GAP_DAYS:
        return "partial_bars"
    return None


def _adjusted(
    found: FoundStop | None,
    splits: Sequence[tuple[datetime, float]],
    entry_at: datetime,
    until: datetime,
) -> tuple[float | None, float | None, str | None]:
    """The stop and target in post-split prices, like the lot."""
    if found is None:
        return None, None, None
    factor = 1.0
    for ts, ratio in splits:
        if entry_at < ts <= until and ratio > 0:
            factor *= ratio
    target = found.target / factor if found.target is not None else None
    return found.price / factor, target, found.source


def _exit_trigger(ledger: Ledger, exit_row: LedgerFill | None) -> str | None:
    """Why a leg closed. Only a person's own order reads ``manual``: an
    exit a risk rule or a halt made is ``risk_rule`` or ``halt`` even when
    its order carries no recorded trigger (REQ-BOOKS-INT-3)."""
    if exit_row is None:
        return None
    order = ledger.orders.get(exit_row.client_id)
    if order is not None:
        if order.order_type in STOP_TYPES:
            return "stop"
        event = order.context.get("option_event")
        if isinstance(event, str) and event:
            return event  # assignment, exercise or expiry
        trigger = order.context.get("trigger")
        if isinstance(trigger, str) and trigger:
            return trigger
    if exit_row.origin == "manual":
        return MANUAL
    return _rule_trigger(exit_row)


#: The client id part a rule's own order carries (``risk.<rule>``, see
#: :func:`stonks.execution.orders.make_client_id`), and the intraday
#: engine's flatten orders.
_RULE_SOURCE_PREFIX = "risk."
_HALT_SOURCES = frozenset({"flatten", "halt", "kill_switch", "circuit_breaker"})


def _rule_trigger(row: LedgerFill) -> str | None:
    """``risk_rule`` or ``halt`` for an exit no strategy and no person
    sent: a risk rule's order (``risk.<rule>`` in its client id, or no
    strategy at all) or a halt's flatten order."""
    parts = row.client_id.split(":")
    if any(p in _HALT_SOURCES for p in parts):
        return "halt"
    if any(p.startswith(_RULE_SOURCE_PREFIX) for p in parts):
        return "risk_rule"
    if row.source == "stonks" and row.strategy_id is None:
        return "risk_rule"
    return None


def _utc(value: datetime) -> datetime:
    if hasattr(value, "to_pydatetime"):
        value = value.to_pydatetime()  # type: ignore[union-attr]
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def parse_ts(value: str) -> datetime:
    """An ISO timestamp from the ledger (naive means UTC)."""
    ts = datetime.fromisoformat(value)
    return ts if ts.tzinfo is not None else ts.replace(tzinfo=UTC)


def _context(raw: Any) -> dict[str, Any]:
    if not raw:
        return {}
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def openings_in_trade_currency(ledger: Ledger, fx: FxRates | None) -> Ledger:
    """``ledger`` with each opening holding priced in the currency its
    ticker's outside trades are in. A DEGIRO export prices a US share in
    dollars and its trades in euros, and one trade counts one currency. With
    no rate for the day the shares open at the price of the first sale after
    it, so nothing is made up: that sale counts no P&L."""
    theirs = {
        f.ticker: f.currency
        for f in ledger.fills
        if f.currency and f.fill_id < HOLDING_ID_BASE and f.source != "stonks"
    }

    def priced(f: LedgerFill) -> LedgerFill:
        want = theirs.get(f.ticker)
        if f.fill_id < HOLDING_ID_BASE or not f.currency or not want or f.currency == want:
            return f
        rate = fx.rate(f.currency, want, f.filled_at.date()) if fx is not None else None
        if rate is not None:
            return replace(f, price=f.price * rate, currency=want)
        sale = next(
            (
                s.price
                for s in ledger.fills
                if s.ticker == f.ticker and s.side == "sell" and s.filled_at > f.filled_at
            ),
            None,
        )
        return f if sale is None else replace(f, price=sale, currency=want)

    fills = tuple(priced(f) for f in ledger.fills)
    return ledger if fills == ledger.fills else replace(ledger, fills=fills)


def load_ledger(state: SqliteState, portfolio_id: str) -> Ledger:
    """One portfolio's fills, orders and applied corporate actions."""
    fill_rows = state.sql(
        f"SELECT f.id, f.order_client_id, f.ticker, {AS_TRADED}, f.fee, f.filled_at,"
        " o.side, o.strategy_id, o.origin FROM fills f"
        " JOIN orders o ON o.client_id = f.order_client_id"
        f" WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ?{own_fills(state, portfolio_id)}"
        " ORDER BY f.filled_at, f.id",
        [portfolio_id],
    )
    fills = tuple(
        LedgerFill(
            fill_id=int(r["id"]),
            client_id=str(r["order_client_id"]),
            ticker=str(r["ticker"]),
            side=r["side"],
            quantity=float(r["quantity"]),
            price=float(r["price"]),
            fee=float(r["fee"] or 0.0),
            filled_at=parse_ts(r["filled_at"]),
            strategy_id=r["strategy_id"],
            origin="manual" if r["origin"] == "manual" else "strategy",
        )
        for r in fill_rows
    )
    trades = outside_trades(state, portfolio_id)
    outside = tuple(
        LedgerFill(
            fill_id=t.ledger_id,
            client_id=f"activity:{t.activity_id}",
            ticker=t.symbol,
            side=t.side,
            quantity=t.quantity,
            price=t.price,
            fee=t.fee,
            filled_at=t.traded_at,
            strategy_id=None,
            origin="manual",
            source=t.source,
            currency=t.currency,
        )
        for t in trades
    )
    # Shares a holdings export proves were held that no trade explains open
    # a trade, so selling them closes one instead of opening a short. Their
    # P&L counts from the day Stonks first knows of them (docs/journal.md).
    opening = tuple(
        LedgerFill(
            fill_id=h.ledger_id,
            client_id=f"holding:{h.ledger_id}",
            ticker=h.symbol,
            side="buy",
            quantity=h.quantity,
            price=h.price,
            fee=0.0,
            filled_at=h.opened_at,
            strategy_id=None,
            origin="manual",
            source="import",
            currency=h.currency,
        )
        for h in opening_holdings(state, portfolio_id, trades)
        if h.price is not None
    )
    outside = (*outside, *opening)
    if outside:
        fills = tuple(sorted((*fills, *outside), key=lambda f: (f.filled_at, f.fill_id)))
    order_rows = state.sql(
        "SELECT client_id, ticker, side, order_type, stop_price, protective, origin,"
        " decision_context_json, created_at FROM orders WHERE portfolio_id = ?",
        [portfolio_id],
    )
    orders = {
        str(r["client_id"]): LedgerOrder(
            client_id=str(r["client_id"]),
            ticker=str(r["ticker"]),
            side=r["side"],
            order_type=str(r["order_type"]),
            stop_price=float(r["stop_price"]) if r["stop_price"] is not None else None,
            protective=bool(r["protective"]),
            context=_context(r["decision_context_json"]),
            created_at=parse_ts(r["created_at"]),
            origin="manual" if r["origin"] == "manual" else "strategy",
        )
        for r in order_rows
    }
    action_rows = state.sql(
        "SELECT ticker, ex_date, kind, value, quantity_before, quantity_after, cash_delta"
        " FROM corporate_action_ledger WHERE portfolio_id = ? AND quantity_before != 0"
        " ORDER BY ex_date",
        [portfolio_id],
    )
    actions = tuple(
        CorporateActionRecord(
            timestamp=datetime.combine(datetime.fromisoformat(r["ex_date"]).date(), time.min, UTC),
            ticker=str(r["ticker"]),
            kind=r["kind"],
            value=float(r["value"]),
            quantity_before=float(r["quantity_before"]),
            quantity_after=float(r["quantity_after"]),
            cash_delta=float(r["cash_delta"]),
        )
        for r in action_rows
    )
    from stonks.options.live.events import settled_fills

    return Ledger(
        fills=fills,
        orders=orders,
        corporate_actions=actions,
        settlements=settled_fills(state, portfolio_id),
    )
