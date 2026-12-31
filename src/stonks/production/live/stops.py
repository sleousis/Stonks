"""Broker-side protective stops (roadmap 19.10, design
``docs/design/live-trading.md`` section 4).

Optional and off by default (``[production.risk.rules.protective_stops]``,
per portfolio and per strategy through the tighten-only overrides). When on,
every position Stonks opened carries one good till cancelled stop at the
broker, so it stays protected while Stonks or the gateway is down:

- **Placement.** After an entry fills, the next sync places a ``stop``
  order that closes the whole position: a sell below a long, a buy above a
  short, ``atr_multiple`` ATRs from the entry price (``fallback_pct`` of it
  without an ATR). A stop never sits beyond the market: when the price has
  already passed the entry-based level, it is measured from the close.
- **Ids.** The stop's client id is the entry's plus ``:stop`` (then
  ``:stop:2``, ...), so it goes through the order state machine,
  reconciliation and every idempotency check like any order. Its OCA group
  is one per position entry (:func:`oca_group_for`). The tick's exits of
  that position join the group (:func:`tag_exits`): at the broker a fill of
  either shrinks the other, so the position is never sold twice.
- **Resizing.** When the position changes, the stop is cancelled and a new
  one placed for the new size. A smaller position keeps the stop price, a
  grown one (a new entry) is priced from the new average cost.
- **Cancelling.** A closed position cancels its stop, and so does turning
  stops off.
- **Attribution.** Only Stonks' own positions get stops: the quantity is
  the book's view (the owner's manual holdings in a shared account are
  never protected, BE-02), and the entry, cost and strategy come from the
  book's own fills. A stop fill is a normal closing fill of the strategy
  that held the lots (``decision_context.trigger == "stop"``), and the
  ``stop_cooldown`` and ``stop_guard`` protections count it as a stop-out.

At a real broker :func:`send_stop_plan` sends the plan through the broker
(cancel first, then place). A broker that says it cannot hold a stop
(``ProtectiveStopHolder``, eToro and Alpaca) is sent none: each position is
reported ``unprotected`` with the reason (REQ-EXEC-DOWN-10). A simulated
book keeps its stops in the ledger: :func:`record_paper_plan` writes them
as working orders and :func:`sweep_paper_stops` fills them from the bar
ranges since they were placed, through the simulated broker's resting
stops.

A stock split changes what a share is, so everything here is compared in
the shares of the run's day (``production.share_basis``): a stop for 100
shares at 180 is, after a 4 for 1 split, the stop for 400 shares at 45. When
the splits cannot be read, a stop of a position the ledger does not explain
stays as it is and no new one is placed for it.

Stops only reduce risk. A stop fills at the market after a gap, so it
limits how long a loss can run while nobody watches, not the size of an
overnight gap.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from typing import TYPE_CHECKING, Any, cast

import pandas as pd

from stonks.core.clock import SYSTEM_CLOCK, Clock
from stonks.core.corporate_actions import CorporateActions
from stonks.core.timeutil import as_datetime
from stonks.core.types import Fill, Order, OrderSide, Portfolio
from stonks.execution.brokers.base import (
    OrderCanceller,
    OrderStateSource,
    close_broker,
    refuses_stops,
)
from stonks.execution.order_state import (
    TERMINAL,
    can_transition,
    current_state,
    mark_unknown,
    unknown_tickers,
    write_state,
)
from stonks.execution.reconcile import NON_TERMINAL_STATUSES, reconcile_order
from stonks.execution.send import send_one
from stonks.logging import get_logger
from stonks.production import send_lock as send_locks
from stonks.production.corporate_actions import load_corporate_actions
from stonks.production.ledger import ledger_columns
from stonks.production.live.practice import own_fills
from stonks.production.rules._stop_settings import ProtectiveStopSettings
from stonks.production.share_basis import order_in_new_shares, share_basis
from stonks.store.newest_bars import read_newest

if TYPE_CHECKING:
    from stonks.backtest.simulated_broker import SimulatedBroker
    from stonks.core.protocols import Broker
    from stonks.store.lake import DuckDBLake
    from stonks.store.state import SqliteState

_log = get_logger("stonks.production.live.stops")

#: ``decision_context.trigger`` of a protective stop.
STOP_TRIGGER = "stop"
_EPS = 1e-9
_OCA_PREFIX = "stk-oca-"

#: Why a working stop is cancelled, in the words the ledger and console show.
CANCEL_WORDS: Mapping[str, str] = {
    "position closed": "the position closed",
    "resized": "replaced by a stop for the new position size",
    "stops turned off": "protective stops were turned off",
    "duplicate": "another stop already protects the position",
}

#: Why a position has no stop while an order for its share is ``unknown``.
NO_ANSWER_YET = "another order for it has no answer from the broker yet"
#: Why a position gets no stop while the splits cannot be read.
SPLITS_UNREAD = "a split may have changed it and the data was not readable"
#: Why it gets none in a run that lost the broker after its orders.
ACCOUNT_UNREAD = "the account could not be read after its orders were sent"

#: The settings of one strategy (``None``: the whole book).
SettingsFor = Callable[[str | None], ProtectiveStopSettings]


# ---- the values --------------------------------------------------------------------


@dataclass(frozen=True)
class Holding:
    """A position Stonks owns and may protect."""

    ticker: str
    #: Signed: shorts are negative.
    quantity: float
    #: The order that opened or last grew the position.
    entry_client_id: str
    #: The average cost of the position.
    entry_price: float
    strategy_id: str | None = None


@dataclass(frozen=True)
class WorkingStop:
    """A protective stop in the ledger that is not finished yet."""

    client_id: str
    ticker: str
    side: OrderSide
    quantity: float
    stop_price: float
    strategy_id: str | None
    oca_group: str | None
    #: The entry it protects (``None`` on a row with no decision context).
    entry_client_id: str | None
    #: The fine order state.
    state: str


@dataclass(frozen=True)
class StopCancel:
    stop: WorkingStop
    #: A key of :data:`CANCEL_WORDS`.
    reason: str


@dataclass(frozen=True)
class StopPlan:
    place: tuple[Order, ...] = ()
    cancel: tuple[StopCancel, ...] = ()
    keep: tuple[WorkingStop, ...] = ()
    #: ``(ticker, reason)`` of positions that get no stop.
    unprotected: tuple[tuple[str, str], ...] = ()

    @property
    def empty(self) -> bool:
        return not self.place and not self.cancel


@dataclass(frozen=True)
class LedgerFill:
    """One fill of the book's own orders, oldest first."""

    client_id: str
    strategy_id: str | None
    ticker: str
    side: OrderSide
    quantity: float
    price: float


@dataclass(frozen=True)
class StopSync:
    """What a sync did."""

    placed: tuple[str, ...] = ()
    cancelled: tuple[str, ...] = ()
    kept: int = 0
    #: Client ids whose send or cancel failed (left for reconciliation).
    failed: tuple[str, ...] = ()
    unprotected: tuple[tuple[str, str], ...] = ()
    #: Stops that filled (a simulated book's sweep).
    filled: tuple[str, ...] = field(default=())

    def as_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"placed": len(self.placed), "cancelled": len(self.cancelled),
                               "kept": self.kept}  # fmt: skip
        if self.failed:
            out["failed"] = list(self.failed)
        if self.unprotected:
            out["unprotected"] = [f"{t}: {r}" for t, r in self.unprotected]
        if self.filled:
            out["filled"] = list(self.filled)
        return out


# ---- the pure part -----------------------------------------------------------------


def stop_client_id(entry_client_id: str, taken: AbstractSet[str]) -> str:
    """``<entry>:stop``, then ``<entry>:stop:2`` and so on past the taken ids."""
    base = f"{entry_client_id}:stop"
    if base not in taken:
        return base
    n = 2
    while f"{base}:{n}" in taken:
        n += 1
    return f"{base}:{n}"


def oca_group_for(portfolio_id: str, ticker: str, entry_client_id: str) -> str:
    """The OCA group of one position entry: stable, short enough for any
    broker, and new for each entry (a broker may refuse to reuse a group
    whose orders already filled)."""
    raw = f"{portfolio_id}|{ticker}|{entry_client_id}".encode()
    return _OCA_PREFIX + hashlib.sha256(raw).hexdigest()[:20]


def _finite(value: float | None) -> float | None:
    return float(value) if value is not None and math.isfinite(value) and value > 0 else None


def stop_price_for(
    holding: Holding,
    settings: ProtectiveStopSettings,
    *,
    atr: float | None,
    close: float | None,
) -> float | None:
    """Where the stop of ``holding`` sits, or ``None`` when there is no room
    for one (the distance reaches zero)."""
    atr = _finite(atr)
    close = _finite(close)
    long = holding.quantity > 0

    def level(reference: float) -> float:
        dist = settings.atr_multiple * atr if atr is not None else reference * settings.fallback_pct
        return reference - dist if long else reference + dist

    price = level(holding.entry_price)
    if close is not None and (price >= close if long else price <= close):
        price = level(close)  # the market already passed it: protect from here
    if price <= _EPS:
        return None
    return round(price, 6)


def plan_stops(
    holdings: Mapping[str, Holding],
    working: Sequence[WorkingStop],
    *,
    settings_for: SettingsFor,
    atr: Mapping[str, float],
    closes: Mapping[str, float],
    portfolio_id: str,
    as_of: date,
    tick_id: str | None = None,
    taken: AbstractSet[str] = frozenset(),
) -> StopPlan:
    """What to place, keep and cancel so every protected holding carries
    exactly one stop of its size (see the module doc)."""
    by_ticker: dict[str, list[WorkingStop]] = {}
    for stop in working:
        by_ticker.setdefault(stop.ticker, []).append(stop)
    taken_ids = set(taken) | {s.client_id for s in working}
    place: list[Order] = []
    cancel: list[StopCancel] = []
    keep: list[WorkingStop] = []
    unprotected: list[tuple[str, str]] = []

    for ticker in sorted(set(by_ticker) | set(holdings)):
        stops = by_ticker.get(ticker, [])
        holding = holdings.get(ticker)
        settings = settings_for(holding.strategy_id) if holding is not None else None
        if holding is None or settings is None or not settings.enabled:
            reason = "position closed" if holding is None else "stops turned off"
            cancel.extend(StopCancel(s, reason) for s in stops)
            continue
        side: OrderSide = "sell" if holding.quantity > 0 else "buy"
        size = abs(holding.quantity)
        match = next(
            (
                s
                for s in stops
                if s.side == side
                and abs(s.quantity - size) <= _EPS * max(1.0, size)
                and s.entry_client_id == holding.entry_client_id
            ),
            None,
        )
        if match is not None:
            keep.append(match)
            cancel.extend(StopCancel(s, "duplicate") for s in stops if s is not match)
            continue
        cancel.extend(StopCancel(s, "resized") for s in stops)
        same_entry = next(
            (s for s in stops if s.side == side and s.entry_client_id == holding.entry_client_id),
            None,
        )
        tick_atr = atr.get(ticker)
        price = (
            same_entry.stop_price
            if same_entry is not None
            else stop_price_for(holding, settings, atr=tick_atr, close=closes.get(ticker))
        )
        if price is None:
            where = "below" if side == "sell" else "above"
            unprotected.append((ticker, f"no room for a stop {where} the price"))
            continue
        client_id = stop_client_id(holding.entry_client_id, taken_ids)
        taken_ids.add(client_id)
        context: dict[str, Any] = {
            "trigger": STOP_TRIGGER,
            "strategy_id": holding.strategy_id,
            "entry_client_id": holding.entry_client_id,
            "entry_price": holding.entry_price,
            "atr": _finite(tick_atr),
            "atr_multiple": settings.atr_multiple,
        }
        if stops:
            context["replaces"] = stops[0].client_id
        place.append(
            Order(
                client_id=client_id,
                ticker=ticker,
                side=side,
                quantity=size,
                order_type="stop",
                stop_price=price,
                time_in_force="gtc",
                position_effect="close",
                strategy_id=holding.strategy_id,
                tick_id=tick_id,
                portfolio_id=portfolio_id,
                oca_group=oca_group_for(portfolio_id, ticker, holding.entry_client_id),
                decision_price=_finite(closes.get(ticker)),
                decided_at=datetime.combine(as_of, time(), UTC),
                decision_context=context,
            )
        )
    return StopPlan(
        place=tuple(place),
        cancel=tuple(cancel),
        keep=tuple(keep),
        unprotected=tuple(unprotected),
    )


def holdings_from_fills(
    fills: Iterable[LedgerFill], positions: Mapping[str, float]
) -> dict[str, Holding]:
    """The holdings of ``positions`` (the book's own view) the fills explain:
    per ticker the average cost, and the order and strategy that opened or
    last grew it. A position the fills do not explain (another side, or no
    fill at all) is not the book's to protect."""
    held: dict[str, float] = {}
    cost: dict[str, float] = {}
    entry: dict[str, LedgerFill] = {}
    for f in fills:
        q = held.get(f.ticker, 0.0)
        signed = f.quantity if f.side == "buy" else -f.quantity
        after = q + signed
        if abs(q) <= _EPS or q * signed > 0:  # opens or grows
            cost[f.ticker] = cost.get(f.ticker, 0.0) + signed * f.price
            entry[f.ticker] = f
        elif abs(after) <= _EPS:  # closed
            cost.pop(f.ticker, None)
            entry.pop(f.ticker, None)
        elif after * q < 0:  # crossed zero: the rest opens the other side
            cost[f.ticker] = after * f.price
            entry[f.ticker] = f
        else:  # shrank
            cost[f.ticker] = cost.get(f.ticker, 0.0) / q * after
        held[f.ticker] = 0.0 if abs(after) <= _EPS else after
    out: dict[str, Holding] = {}
    for ticker in sorted(positions):
        qty = float(positions[ticker])
        q = held.get(ticker, 0.0)
        if abs(qty) <= _EPS or ticker not in entry or q * qty <= 0:
            continue
        first = entry[ticker]
        out[ticker] = Holding(
            ticker=ticker,
            quantity=qty,
            entry_client_id=first.client_id,
            entry_price=abs(cost[ticker] / q),
            strategy_id=first.strategy_id,
        )
    return out


def tag_exits(orders: Sequence[Order], working: Sequence[WorkingStop]) -> list[Order]:
    """Orders that shrink a position with a working stop (the stop's side,
    never a short sale) join the stop's OCA group, so a fill of either
    shrinks the other at the broker."""
    stops = {s.ticker: s for s in working if s.oca_group}
    out: list[Order] = []
    for order in orders:
        stop = stops.get(order.ticker)
        shrinks = stop is not None and order.side == stop.side and order.position_effect != "open"
        if stop is not None and shrinks and not order.oca_group:
            out.append(replace(order, oca_group=stop.oca_group))
        else:
            out.append(order)
    return out


# ---- reading the ledger and the lake ---------------------------------------------------


def stops_recorded(state: SqliteState) -> bool:
    """Whether the ledger has the protective stop columns (migration 036)."""
    return "protective" in ledger_columns(state, "orders")


def load_ledger_fills(
    state: SqliteState,
    portfolio_id: str,
    actions: CorporateActions | None,
    *,
    on: date,
    by_hand: bool = False,
) -> list[LedgerFill]:
    """The book's own fills (manual orders are the person's) in the shares
    of day ``on``, oldest first. ``by_hand``: the person's instead."""
    cols = ledger_columns(state, "orders")
    if "origin" not in cols:
        manual = " AND 1 = 0" if by_hand else ""
    else:
        manual = f" AND o.origin {'=' if by_hand else '<>'} 'manual'"
    manual += own_fills(state, portfolio_id)
    rows = state.sql(
        "SELECT f.order_client_id, o.strategy_id, f.ticker, o.side, f.quantity, f.price,"
        " f.split_factor, f.filled_at"
        " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
        f" WHERE f.portfolio_id = ?{manual} ORDER BY f.filled_at, f.id",
        [portfolio_id],
    )
    basis = share_basis(state, portfolio_id, actions, on=on)
    out: list[LedgerFill] = []
    for r in rows:
        factor = basis.fill_factor(r["ticker"], _day(r["filled_at"]), moved=r["split_factor"])
        out.append(
            LedgerFill(
                client_id=r["order_client_id"],
                strategy_id=r["strategy_id"],
                ticker=r["ticker"],
                side=r["side"],
                quantity=float(r["quantity"]) * factor,
                price=float(r["price"]) / factor,
            )
        )
    return out


def load_working_stops(
    state: SqliteState, portfolio_id: str, actions: CorporateActions | None, *, on: date
) -> list[WorkingStop]:
    """The book's protective stops that are not finished, in the shares of
    day ``on``, oldest first. A stop a person attached to a manual entry is
    theirs and left out (``production.manual_stops``, roadmap 23.4)."""
    if not stops_recorded(state):
        return []
    marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    manual = " AND origin <> 'manual'" if "origin" in ledger_columns(state, "orders") else ""
    rows = state.sql(
        "SELECT client_id, ticker, side, quantity, stop_price, strategy_id, oca_group, state,"
        " status, decision_context_json, decided_at, created_at, updated_at FROM orders"
        f" WHERE portfolio_id = ? AND protective = 1 AND status IN ({marks}){manual}"
        " ORDER BY created_at, rowid",
        [portfolio_id, *NON_TERMINAL_STATUSES],
    )
    basis = share_basis(state, portfolio_id, actions, on=on)
    out: list[WorkingStop] = []
    for r in rows:
        context = _context(r["decision_context_json"])
        factor = basis.order_factor(
            r["ticker"], placed_day(r), status=r["status"], updated_at=r["updated_at"]
        )
        out.append(
            WorkingStop(
                client_id=r["client_id"],
                ticker=r["ticker"],
                side=r["side"],
                quantity=float(r["quantity"]) * factor,
                stop_price=float(r["stop_price"] or 0.0) / factor,
                strategy_id=r["strategy_id"],
                oca_group=r["oca_group"],
                entry_client_id=context.get("entry_client_id"),
                state=r["state"] or r["status"],
            )
        )
    return out


def stop_ids(state: SqliteState, portfolio_id: str) -> set[str]:
    """Every protective stop client id the book ever used."""
    if not stops_recorded(state):
        return set()
    rows = state.sql(
        "SELECT client_id FROM orders WHERE portfolio_id = ? AND protective = 1", [portfolio_id]
    )
    return {r["client_id"] for r in rows}


def _context(raw: object) -> dict[str, Any]:
    if not isinstance(raw, str) or not raw:
        return {}
    try:
        value = json.loads(raw)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def load_atr(
    lake: DuckDBLake | None,
    tickers: Sequence[str],
    as_of: date,
    window: int,
    actions: CorporateActions,
) -> tuple[dict[str, float], dict[str, float]]:
    """``(ATR, last close)`` per ticker from the traded daily bars up to
    ``as_of``, in the major currency unit (pounds, not pence) and in the
    shares of ``as_of``: a bar from before a split of ``actions`` is not a
    price jump. A ticker with too few bars has no ATR."""
    return atr_from_bars(read_stop_bars(lake, tickers, as_of, window), window, actions)


@dataclass(frozen=True)
class StopBars:
    """The daily bars stops are measured on: everything a stop plan needs
    from the lake. A simulated book reads them before the transaction that
    writes its stops, so no lake read holds up the state database's other
    writers."""

    as_of: date
    #: ``ticker, date, high, low, close``, oldest first.
    frame: pd.DataFrame
    #: Quoted price to major unit, where they differ.
    scales: Mapping[str, float]


def read_stop_bars(
    lake: DuckDBLake | None, tickers: Sequence[str], as_of: date, window: int
) -> StopBars | None:
    """The bars of ``tickers`` that an ATR over ``window`` days reads."""
    from stonks.fx.units import price_scales

    if lake is None or not tickers:
        return None
    bars = _atr_bars(window)
    df = read_newest(
        lake,
        tickers,
        as_of,
        lambda relation, names: lake.sql(
            f"""
            SELECT ticker, date, high, low, close FROM (
                SELECT ticker, date, high, low, close,
                       row_number() OVER (PARTITION BY ticker ORDER BY date DESC) AS rn
                  FROM {relation}
                 WHERE ticker = ANY(?) AND date <= ?)
             WHERE rn <= ? ORDER BY ticker, date
            """,
            [names, as_of, bars],
        ),
        bars=bars,
    )
    return StopBars(as_of=as_of, frame=df, scales=price_scales(lake, tickers))


def _atr_bars(window: int) -> int:
    """Wilder's average settles over a few windows."""
    return window * 3 + 1


def atr_from_bars(
    bars: StopBars | None,
    window: int,
    actions: CorporateActions,
    tickers: Collection[str] | None = None,
) -> tuple[dict[str, float], dict[str, float]]:
    """:func:`load_atr` of the bars read (of ``tickers`` only when given)."""
    from stonks.features.indicators import atr as wilder_atr

    atrs: dict[str, float] = {}
    closes: dict[str, float] = {}
    if bars is None:
        return atrs, closes
    for ticker, rows in bars.frame.groupby("ticker", sort=True):
        name = str(ticker)
        if tickers is not None and name not in tickers:
            continue
        group = rows.tail(_atr_bars(window))
        scale = bars.scales.get(name, 1.0) / pd.Series(
            [
                actions.split_factor(name, after=as_datetime(t).date(), through=bars.as_of)
                for t in group["date"]
            ],
            index=group.index,
        )
        high = pd.Series(group["high"], dtype=float) * scale
        low = pd.Series(group["low"], dtype=float) * scale
        close = pd.Series(group["close"], dtype=float) * scale
        closes[name] = float(close.iloc[-1])
        series = wilder_atr(high, low, close, window)
        last = series.iloc[-1] if len(series) else float("nan")
        if last == last and last > 0:  # not NaN
            atrs[name] = float(last)
    return atrs, closes


def book_settings(policy: Any, overrides: Mapping[str, Any]) -> SettingsFor:
    """The protective stop settings of each strategy's slice (the book's
    policy for the whole book or a strategy without an override)."""
    from stonks.production.rules._common import settings_of

    def for_strategy(strategy_id: str | None) -> ProtectiveStopSettings:
        slice_policy = overrides.get(strategy_id) if strategy_id is not None else None
        found = settings_of(slice_policy if slice_policy is not None else policy,
                            "protective_stops")  # fmt: skip
        return found if isinstance(found, ProtectiveStopSettings) else ProtectiveStopSettings()

    return for_strategy


def enabled_settings(policy: Any, overrides: Mapping[str, Any]) -> list[ProtectiveStopSettings]:
    """The settings of the book and of each strategy slice that turn stops on."""
    settings = book_settings(policy, overrides)
    return [found for sid in (None, *overrides) if (found := settings(sid)).enabled]


def any_enabled(policy: Any, overrides: Mapping[str, Any]) -> bool:
    """Whether the book or any strategy slice turns stops on."""
    return bool(enabled_settings(policy, overrides))


# ---- planning a book ---------------------------------------------------------------------


def plan_book(
    state: SqliteState,
    lake: DuckDBLake | None,
    *,
    portfolio_id: str,
    positions: Mapping[str, float],
    settings_for: SettingsFor,
    as_of: date,
    actions: CorporateActions | None,
    tick_id: str | None = None,
    unsure: AbstractSet[str] = frozenset(),
    unsure_why: str = SPLITS_UNREAD,
    bars: StopBars | None = None,
) -> StopPlan:
    """The stop plan of one book: its own ``positions`` in the shares of
    ``as_of``, its recorded fills and its working stops, both carried over
    the splits of ``actions``. A position in ``unsure`` keeps the stop it has
    and gets no new one (``unsure_why``). ``bars``: read before (:class:`StopBars`), and the
    lake is then left alone."""
    working = load_working_stops(state, portfolio_id, actions, on=as_of)
    fills = load_ledger_fills(state, portfolio_id, actions, on=as_of)
    holdings = holdings_from_fills(fills, positions)
    enabled = {t for t, h in holdings.items() if settings_for(h.strategy_id).enabled}
    waiting = enabled & unsure
    kept = [s for s in working if s.ticker in waiting]
    bare = waiting - {s.ticker for s in kept}
    plan = _plan_sure(
        state,
        lake,
        {t: h for t, h in holdings.items() if t not in waiting},
        [s for s in working if s.ticker not in waiting],
        sorted(enabled - waiting),
        portfolio_id=portfolio_id,
        settings_for=settings_for,
        as_of=as_of,
        actions=share_basis(state, portfolio_id, actions, on=as_of).actions,
        tick_id=tick_id,
        bars=bars,
    )
    return replace(
        plan,
        keep=(*plan.keep, *kept),
        unprotected=(*plan.unprotected, *((t, unsure_why) for t in sorted(bare))),
    )


def _plan_sure(
    state: SqliteState,
    lake: DuckDBLake | None,
    holdings: Mapping[str, Holding],
    working: Sequence[WorkingStop],
    protected: Sequence[str],
    *,
    portfolio_id: str,
    settings_for: SettingsFor,
    as_of: date,
    actions: CorporateActions,
    tick_id: str | None,
    bars: StopBars | None,
) -> StopPlan:
    if not protected and not working:
        return StopPlan()
    windows = {settings_for(holdings[t].strategy_id).atr_window for t in protected}
    atr: dict[str, float] = {}
    closes: dict[str, float] = {}
    for window in sorted(windows):
        names = [t for t in protected if settings_for(holdings[t].strategy_id).atr_window == window]
        got_atr, got_close = (
            load_atr(lake, names, as_of, window, actions)
            if bars is None
            else atr_from_bars(bars, window, actions, names)
        )
        atr.update(got_atr)
        closes.update(got_close)
    return plan_stops(
        holdings,
        working,
        settings_for=settings_for,
        atr=atr,
        closes=closes,
        portfolio_id=portfolio_id,
        as_of=as_of,
        tick_id=tick_id,
        taken=stop_ids(state, portfolio_id),
    )


# ---- at a real broker ----------------------------------------------------------------------


def send_stop_plan(
    state: SqliteState,
    broker: object,
    plan: StopPlan,
    *,
    portfolio_id: str,
    clock: Clock = SYSTEM_CLOCK,
) -> StopSync:
    """Send ``plan`` through ``broker``: cancels first, then new stops.
    Every order goes through the state machine and is synced by client id
    right after. A failure leaves the row for reconciliation and never
    raises. A broker that cannot hold a stop gets no new one, so the ledger
    keeps no order it was always going to refuse.

    No new stop goes out for a share that has an order with no answer yet
    (REQ-LEAD-BRK-4): that order may have sold the shares already. A stop
    that was to be replaced then keeps working. The next sync, after
    reconciliation, does the rest."""
    cancelled: list[str] = []
    placed: list[str] = []
    failed: list[str] = []
    unprotected = list(plan.unprotected)
    kept = len(plan.keep)
    waiting = unknown_tickers(state, portfolio_id)
    #: held shares whose old stop still works, or may
    stopped: set[str] = set()
    for c in plan.cancel:
        if c.reason == "resized" and c.stop.ticker in waiting and c.stop.state != "unknown":
            kept += 1
            stopped.add(c.stop.ticker)
        elif _cancel_at_broker(state, broker, c, clock):
            cancelled.append(c.stop.client_id)
        else:
            failed.append(c.stop.client_id)
            stopped.add(c.stop.ticker)
    refused = refuses_stops(broker)
    if refused is not None:
        unprotected += [(o.ticker, str(refused.sentence)) for o in plan.place]
    to_place = plan.place if refused is None else ()
    # One wait for another sender, however many stops: a stop never waits for
    # good, it goes out even while another send holds the portfolio. The
    # caller decided what a halt does to it.
    wait = send_locks.SEND_WAIT_SECONDS if to_place else 0.0
    with send_locks.send_lock(state, portfolio_id, wait=wait):
        for order in to_place:
            cid = order.client_id
            existing = current_state(state, cid)
            if existing is not None and existing not in ("rejected", "cancelled"):
                continue  # sent before (a crash after the send)
            if order.ticker in unknown_tickers(state, portfolio_id):
                _log.warning("stops.held_by_unknown", client_id=cid)
                if order.ticker not in stopped:
                    unprotected.append((order.ticker, NO_ANSWER_YET))
                continue
            result = send_one(
                state,
                cast("Broker", broker),
                order,
                portfolio_id=portfolio_id,
                clock=clock,
                resend="ended",
                wait=0.0,
                without_lock=True,
            )
            if result.outcome == "sent":
                placed.append(cid)
            elif result.outcome != "known":
                failed.append(cid)
    sync = StopSync(
        placed=tuple(placed),
        cancelled=tuple(cancelled),
        kept=kept,
        failed=tuple(failed),
        unprotected=tuple(unprotected),
    )
    _log.info("stops.synced", portfolio_id=portfolio_id, **sync.as_dict())
    return sync


@dataclass(frozen=True)
class LiveBook:
    """A book at a real broker, as the ``live_stops`` job sees it."""

    portfolio_id: str
    settings_for: SettingsFor
    #: The book or one of its strategies turns stops on.
    enabled: bool


def live_books_of(plan: Any, settings: Any) -> list[LiveBook]:
    """The books of a tick plan that trade at a real broker: the default
    portfolio at an external ``[brokers].kind``, and every auto (or
    approve) book traded through its connection."""
    from stonks.production.tick import trades_live

    out: list[LiveBook] = []
    for book in plan.books:
        connection = book.spec.broker == "connection" and book.mode == "auto" and book.account
        if not (trades_live(book, settings) or connection):
            continue
        overrides = book.spec.risk_overrides
        out.append(
            LiveBook(
                portfolio_id=book.portfolio_id,
                settings_for=book_settings(book.spec.risk, overrides),
                enabled=any_enabled(book.spec.risk, overrides),
            )
        )
    return out


def sync_live_books(
    state: SqliteState,
    lake: DuckDBLake | None,
    books: Iterable[LiveBook],
    open_broker: Callable[[str], object],
    *,
    as_of: date,
    clock: Clock = SYSTEM_CLOCK,
) -> dict[str, dict[str, Any]]:
    """The ``live_stops`` job: after the opening auction, give the entries
    that just filled their stops (and resize or cancel the rest) without
    waiting for the evening tick. Per book: open the broker, reconcile every
    open order (the startup gate: nothing is sent while one is unknown),
    read the book's own positions, then send the plan. A halt of new orders
    pauses it. One book's failure never stops the others.

    The account counts in today's shares and the ledger in those of each
    fill, so the splits come from ``lake``. While it cannot be read, only the
    splits the daily run recorded are known: a position whose size the ledger
    does not explain keeps its stop, whatever its size, and gets no new one."""
    from stonks.execution.reconcile import startup_reconcile
    from stonks.production.halts import active_halts
    from stonks.production.manual_stops import awaiting_manual_stops, sync_manual_stops
    from stonks.production.ownership import managed_view, manual_positions, owned_positions

    out: dict[str, dict[str, Any]] = {}
    for book in books:
        pid = book.portfolio_id
        manual = awaiting_manual_stops(state, pid)
        if not book.enabled and not manual and not load_working_stops(state, pid, None, on=as_of):
            continue
        broker: Any = None
        try:
            broker = open_broker(pid)
            if not isinstance(broker, OrderStateSource):
                out[pid] = {"error": "the broker cannot look orders up by client id"}
                continue
            startup = startup_reconcile(
                cast("Broker", broker), state, portfolio_id=pid, clock=clock
            )
            if startup.unresolved:
                out[pid] = {"skipped": "orders_unreconciled"}
                continue
            owner = state.sql("SELECT owner_id FROM portfolios WHERE id = ?", [pid])
            halts = active_halts(
                state, as_of, portfolio_id=pid, user_id=owner[0]["owner_id"] if owner else None
            )
            if any(h.halt == "all" for h in halts):
                out[pid] = {"paused": "a halt holds new orders"}
                continue
            account = broker.fetch_portfolio()  # type: ignore[attr-defined]
            actions = _book_actions(state, lake, pid)
            owned = owned_positions(state, pid, actions, on=as_of)
            unsure: frozenset[str] = frozenset()
            if actions is None:
                by_hand = manual_positions(state, pid, None, on=as_of)
                unsure = _unexplained(account.positions, owned, by_hand)
                if unsure:
                    _log.warning("stops.splits_unread", portfolio_id=pid, tickers=sorted(unsure))
            view, _ = managed_view(account, owned)
            plan = plan_book(
                state,
                lake,
                portfolio_id=pid,
                positions=view.positions,
                settings_for=book.settings_for,
                as_of=as_of,
                actions=actions,
                unsure=unsure,
            )
            out[pid] = send_stop_plan(state, broker, plan, portfolio_id=pid, clock=clock).as_dict()
            if manual:
                # the stops people attached to their own manual entries (23.4)
                placed = sync_manual_stops(
                    state, broker, pid, actions, on=as_of, unsure=unsure, clock=clock
                )
                out[pid]["manual_placed"] = len(placed)
        except Exception as exc:
            _log.warning("stops.book_failed", portfolio_id=pid, error=str(exc))
            out[pid] = {"error": f"{type(exc).__name__}: {exc}"}
        finally:
            # one gateway session per book and run
            close_broker(broker)
    return out


def _book_actions(
    state: SqliteState, lake: DuckDBLake | None, portfolio_id: str
) -> CorporateActions | None:
    """The splits the portfolio's ledger is read with, ``None`` when the
    lake cannot be read."""
    from stonks.production.ownership import traded_tickers

    if lake is None:
        return None
    try:
        return load_corporate_actions(lake, traded_tickers(state, [portfolio_id]))
    except Exception as exc:
        _log.warning("stops.no_corporate_actions", portfolio_id=portfolio_id, error=str(exc))
        return None


def _unexplained(account: Mapping[str, float], *ledger: Mapping[str, float]) -> frozenset[str]:
    """The tickers of ``ledger`` the account holds another quantity of: a
    split nobody could read, or shares that did not come through Stonks."""
    ours: dict[str, float] = {}
    for part in ledger:
        for ticker, quantity in part.items():
            ours[ticker] = ours.get(ticker, 0.0) + quantity
    out: set[str] = set()
    for ticker, quantity in ours.items():
        held = float(account.get(ticker, 0.0))
        if abs(held) > _EPS and abs(held - quantity) > _EPS * max(1.0, abs(held)):
            out.add(ticker)
    return frozenset(out)


def _cancel_at_broker(state: SqliteState, broker: object, c: StopCancel, clock: Clock) -> bool:
    cid = c.stop.client_id
    words = CANCEL_WORDS.get(c.reason, c.reason)
    current = current_state(state, cid)
    if current is None or current in TERMINAL:
        return True
    if current == "unknown":
        return False  # reconciliation settles it first
    if not isinstance(broker, OrderCanceller):
        _log.warning("stops.cancel_unsupported", client_id=cid)
        return False
    try:
        requested = broker.cancel_order(cid)
    except Exception as exc:
        _log.warning("stops.cancel_failed", client_id=cid, error=str(exc))
        mark_unknown(state, cid, f"cancel outcome unknown: {exc}"[:500], clock=clock)
        return False
    if requested and can_transition(current, "pending_cancel"):  # type: ignore[arg-type]
        write_state(state, cid, "pending_cancel", reason=words, clock=clock)
    if isinstance(broker, OrderStateSource):
        try:
            reconcile_order(broker, state, cid, reject_unknown=False)
        except Exception as exc:
            _log.warning("stops.sync_failed", client_id=cid, error=str(exc))
    after = current_state(state, cid)
    if after is not None and after not in TERMINAL and not requested:
        # the broker has nothing working under this id
        if can_transition(after, "cancelled"):
            write_state(state, cid, "cancelled", reason=words, clock=clock)
    elif after == "cancelled":
        state.execute("UPDATE orders SET status_reason = ? WHERE client_id = ?", [words, cid])
    return True


# ---- a simulated book --------------------------------------------------------------------


def record_paper_plan(state: SqliteState, plan: StopPlan, *, portfolio_id: str) -> StopSync:
    """Write ``plan`` for a simulated book, whose stops live in the ledger:
    new stops are working (``accepted``) rows, cancelled ones end
    ``cancelled``. Call inside the transaction that writes the run's
    snapshot."""
    from stonks.production.tick import _record_order

    cancelled: list[str] = []
    for c in plan.cancel:
        current = current_state(state, c.stop.client_id)
        if current is None or not can_transition(current, "cancelled"):
            continue
        write_state(
            state, c.stop.client_id, "cancelled", reason=CANCEL_WORDS.get(c.reason, c.reason)
        )
        cancelled.append(c.stop.client_id)
    placed: list[str] = []
    for order in plan.place:
        if current_state(state, order.client_id) is not None:
            continue
        _record_order(state, order, status="pending", portfolio_id=portfolio_id)
        write_state(state, order.client_id, "accepted")
        placed.append(order.client_id)
    return StopSync(
        placed=tuple(placed),
        cancelled=tuple(cancelled),
        kept=len(plan.keep),
        unprotected=plan.unprotected,
    )


def _stop_order(row: Any, portfolio_id: str) -> Order:
    decided = row["decided_at"]
    return Order(
        client_id=row["client_id"],
        ticker=row["ticker"],
        side=row["side"],
        quantity=float(row["quantity"]),
        order_type=row["order_type"],
        stop_price=float(row["stop_price"]),
        limit_price=row["limit_price"],
        time_in_force="gtc",
        position_effect="close",
        strategy_id=row["strategy_id"],
        tick_id=row["tick_id"],
        portfolio_id=portfolio_id,
        oca_group=row["oca_group"],
        decided_at=datetime.fromisoformat(decided) if decided else None,
        decision_context=_context(row["decision_context_json"]),
    )


def sweep_paper_stops(
    state: SqliteState,
    lake: DuckDBLake | None,
    portfolio: Portfolio,
    *,
    portfolio_id: str,
    as_of: date,
    actions: CorporateActions | None,
    make_broker: Callable[[Portfolio], SimulatedBroker] | None = None,
) -> list[tuple[Order, Fill]]:
    """Fill a simulated book's working stops from the daily bars after the
    day each was placed, up to ``as_of``, through the simulated broker's
    resting stops. The bars and the stops are read in the shares of
    ``portfolio``, those of ``as_of``: a split is not a fall, and a quote in
    pence is read in pounds. ``portfolio`` changes in place. Returns each
    stop that filled (as filled) with its fill, in the shares of the day it
    filled, for the caller to record with the run's snapshot
    (:func:`write_as_filled`)."""
    from stonks.backtest.simulated_broker import SimulatedBroker
    from stonks.production.paper_fills import load_open_bars, session_time

    if lake is None or not stops_recorded(state):
        return []
    marks = ",".join("?" for _ in NON_TERMINAL_STATUSES)
    rows = state.sql(
        "SELECT client_id, ticker, side, quantity, order_type, stop_price, limit_price,"
        " strategy_id, tick_id, oca_group, decided_at, decision_context_json, created_at,"
        " status, updated_at"
        f" FROM orders WHERE portfolio_id = ? AND protective = 1 AND status IN ({marks})"
        " AND stop_price IS NOT NULL ORDER BY created_at, rowid",
        [portfolio_id, *NON_TERMINAL_STATUSES],
    )
    if not rows:
        return []
    basis = share_basis(state, portfolio_id, actions, on=as_of)
    stops: list[tuple[Order, date]] = []
    for r in rows:
        placed = placed_day(r)
        factor = basis.order_factor(
            r["ticker"], placed, status=r["status"], updated_at=r["updated_at"]
        )
        stops.append((order_in_new_shares(_stop_order(r, portfolio_id), factor), placed))
    stopped = sorted({o.ticker for o, _ in stops})
    bars = load_open_bars(lake, stopped, min(day for _, day in stops), as_of)
    broker = make_broker(portfolio) if make_broker is not None else SimulatedBroker(portfolio)
    by_id = {o.client_id: o for o, _ in stops}
    out: list[tuple[Order, Fill]] = []
    for bar_day in sorted(bars):
        row = bars[bar_day]
        factors = {t: basis.factor(t, bar_day) for t in row}
        for order, placed in stops:
            if placed < bar_day:
                broker.place_order(order)  # rests; a no-op once resting or filled
        broker.set_prices(
            {t: b.open / factors[t] for t, b in row.items()},
            bar_day,
            highs={t: b.high / factors[t] for t, b in row.items() if b.high is not None},
            lows={t: b.low / factors[t] for t, b in row.items() if b.low is not None},
        )
        for f in broker.trigger_resting():
            factor = factors[f.ticker]
            fill = replace(
                f,
                quantity=f.quantity / factor,
                price=f.price * factor,
                filled_at=session_time(f.ticker, bar_day),
            )
            order = replace(by_id[f.order_client_id], quantity=f.quantity)
            out.append((order_in_new_shares(order, 1.0 / factor), fill))
            _log.info(
                "stops.paper_filled",
                portfolio_id=portfolio_id,
                client_id=fill.order_client_id,
                price=fill.price,
                quantity=fill.quantity,
            )
    # a stop the bars could not fill but whose position is gone is cancelled
    # by the run's plan, not here
    return out


def write_as_filled(state: SqliteState, swept: Iterable[tuple[Order, Fill]]) -> None:
    """The row of each stop :func:`sweep_paper_stops` filled says what
    traded (TO-11): its quantity and its price in the shares of the day it
    filled. Call inside the transaction that records the fills."""
    for order, _ in swept:
        state.execute(
            "UPDATE orders SET quantity = ?, stop_price = ?, limit_price = ? WHERE client_id = ?",
            [order.quantity, order.stop_price, order.limit_price, order.client_id],
        )


def placed_day(row: Any) -> date:
    """The day an order row was decided on: its quantity and its prices
    count in the shares of that day until the daily run rewrites them."""
    raw = row["decided_at"] or row["created_at"]
    return datetime.fromisoformat(str(raw)).date()


def _day(raw: object) -> date:
    return date.fromisoformat(str(raw)[:10])
