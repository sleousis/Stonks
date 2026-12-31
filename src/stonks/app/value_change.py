"""ValueChangeService: why one portfolio's value changed over a period
(REQ-PORT-PNL-22). It reads the two snapshots the P&L rows compare and what
the book did between them, and :mod:`stonks.insights.value_change` splits
the difference.

- **Trades** are the book's own fills and the trades a broker sync or an
  import brought, each once. A broker's snapshot shows what filled before it
  was taken, a simulated one everything up to its trading day.
- **Prices** are the broker's own for a synced snapshot, else the stored
  close on or before the snapshot's day.
- **Currency**: a book at a broker is valued in its base currency at each
  day's stored rate. A simulated book counts foreign shares one for one
  (REQ-PORT-PNL-18), so it has no currency part, and a note says so.
- A currency with no rate is never guessed. Its holdings stay out of the
  split, and their effect shows in what is left over.
- A split or a dividend that reached a simulated book after its ex-date
  counts in a snapshot from its ex-date on, as the P&L rows count it
  (REQ-PORT-PNL-19), and never again on the night it was booked.
- A period covers one return series: paper results are never read as real
  money (REQ-BOOKS-INT-1).

Callers resolve ``portfolio_id`` through ``PortfolioService.resolve`` first.
"""

from __future__ import annotations

import json
from collections import defaultdict
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, time
from typing import Any

from pydantic import BaseModel, Field

from stonks.accounts.models import DEFAULT_PORTFOLIO_ID
from stonks.app.context import AppContext
from stonks.app.insights import return_segments
from stonks.app.serialize import finite
from stonks.connections.activity_match import matched_import_ids
from stonks.connections.outside_trades import outside_trades
from stonks.core.corporate_actions import Split
from stonks.core.instruments import InstrumentBook
from stonks.fx import FxRates, load_fx_rates
from stonks.fx.units import MoneyUnits, latest_marks, money_units
from stonks.insights.flows import flows_between, lake_fx_loader
from stonks.insights.models import Period, PeriodPnl
from stonks.insights.pnl import period_pnl
from stonks.insights.series import SeriesKind
from stonks.insights.unconfirmed import unconfirmed_inflows
from stonks.insights.value_change import (
    CashMove,
    Line,
    MoveKind,
    Parts,
    Snapshot,
    SplitEvent,
    TradeEvent,
    ValueChange,
    explain_change,
)
from stonks.production.ledger import ledger_filter
from stonks.production.pnl import DEFAULT_MAX_GAP_DAYS, load_pnl
from stonks.production.pnl_restate import LateEvent, late_events
from stonks.store.corporate_actions import LakeCorporateActions, new_events
from stonks.store.fills import AS_TRADED

_IN = "The base currency every amount is in."


class ValuePartsView(BaseModel):
    """What each cause added to the value, or took from it when negative."""

    price: float = Field(
        description="Price moves of the shares held at the start, up to the end or their sale."
    )
    exchange_rates: float = Field(description="What moves of exchange rates added.")
    trades: float = Field(
        description="What the shares bought (or sold short) in the period made since. The money "
        "a purchase cost is not a loss and is not in here."
    )
    dividends: float = Field(description="Dividends received, net of withholding.")
    costs: float = Field(description="Fees, slippage and financing, negative when paid.")
    cash: float = Field(description="Interest and other cash entries.")
    deposits: float = Field(description="Deposits less withdrawals. Money moved, never a gain.")
    unexplained: float = Field(description="What is left over, never folded into another part.")
    total: float = Field(description="The sum of the parts.")
    currency: str = Field(description=_IN)


class ValueCostsView(BaseModel):
    """The costs part by kind, negative when paid."""

    fees: float = Field(description="Fees of the trades.")
    slippage: float = Field(
        description="Fill price against the market price when the order arrived. 0 when no "
        "arrival price was recorded."
    )
    other: float = Field(description="Borrow fees, debit interest and fees of no trade.")
    currency: str = Field(description=_IN)


class ValueUnexplainedView(BaseModel):
    """Where the left over amount was found. The three can cancel."""

    shares: float = Field(
        description="Shares held at the end that no trade or split accounts for, at the end price."
    )
    cash: float = Field(description="Cash that moved with no entry behind it.")
    prices: float = Field(
        description="The snapshots' own values against the prices known now: a price corrected "
        "later, a holding with no price, or a split booked late."
    )
    currency: str = Field(description=_IN)


class HoldingChangeView(BaseModel):
    symbol: str
    start_value: float | None = Field(description="Null when it had no price or rate.")
    end_value: float | None = Field(description="Null when it had no price or rate.")
    currency: str = Field(description=_IN)
    parts: ValuePartsView


class ValueChangeView(BaseModel):
    portfolio_id: str
    period: Period
    currency: str = Field(description=_IN)
    series: SeriesKind = Field(description="paper, or live (real money).")
    start_day: date | None = Field(description="Null when the history does not reach back so far.")
    end_day: date | None
    start_value: float | None
    end_value: float | None
    change: float | None = Field(description="end_value less start_value: the sum of the parts.")
    gain: float | None = Field(
        description="The change with deposits and withdrawals taken out. Null when one of them "
        "has no exchange rate or cash is not confirmed as a deposit, since the gain would "
        "then hold money that was moved."
    )
    unconfirmed: float | None = Field(
        default=None,
        description="Cash that went up at the broker with no listed reason. It is in what is "
        "left over. Null when there is none.",
    )
    parts: ValuePartsView | None
    costs: ValueCostsView | None
    unexplained: ValueUnexplainedView | None
    holdings: list[HoldingChangeView] = Field(
        default_factory=list, description="One row per holding, the largest effect first."
    )
    account: ValuePartsView | None = Field(
        description="What belongs to no holding. The holdings and this row add up to the change."
    )
    unpriced: list[str] = Field(
        default_factory=list, description="Holdings with no price or rate, left out of the split."
    )
    fx_missing: list[str] = Field(default_factory=list, description="Currencies with no rate.")
    currency_not_counted: bool = Field(
        default=False,
        description="True when a paper portfolio holds shares in another currency: it counts them "
        "one for one, so currency moves are not in its value.",
    )
    notes: list[str] = Field(default_factory=list)


@dataclass(frozen=True)
class _Book:
    id: str
    base: str
    #: Its cash and value are a broker's, in the base currency.
    at_broker: bool


@dataclass(frozen=True)
class _Shot:
    """One stored snapshot, not priced yet."""

    day: date
    taken_at: datetime
    cash: float
    total: float
    positions: Mapping[str, float]
    #: Broker rows by symbol: quantity, value (or none), currency.
    broker: Mapping[str, tuple[float, float | None, str | None]] = field(default_factory=dict)
    #: Splits and dividends that reached the lake after this snapshot, though
    #: their ex-date was before it.
    late: tuple[LateEvent, ...] = ()

    def restated(self, closes: Mapping[str, float]) -> _Shot:
        """The snapshot with its late events in it, a split as the shares it
        added, at the day's own close."""
        cash, positions = self.cash, dict(self.positions)
        for e in self.late:
            close = closes.get(e.ticker) if e.cause == "split" else None
            if close:
                positions[e.ticker] = positions.get(e.ticker, 0.0) + e.change / close
            else:
                cash += e.change
        return replace(
            self,
            cash=cash,
            total=self.total + sum(e.change for e in self.late),
            positions=positions,
            late=(),
        )

    def shows(self, day: date, at: datetime | None, *, at_broker: bool) -> bool:
        """Whether the snapshot already has what happened then. ``at`` is
        ``None`` when only the day is known."""
        if at_broker and at is not None:
            return at <= self.taken_at
        return day <= self.day


@dataclass(frozen=True)
class _Trade:
    symbol: str
    day: date
    at: datetime | None
    quantity: float
    price: float
    currency: str | None
    fee: float
    fee_currency: str | None = None
    fee_rate: float | None = None
    arrival: float | None = None


@dataclass(frozen=True)
class _Move:
    kind: MoveKind
    day: date
    amount: float
    currency: str | None
    symbol: str | None


@dataclass
class _Between:
    """What the second snapshot shows and the first does not."""

    trades: list[_Trade]
    moves: list[_Move]


class ValueChangeService:
    def __init__(self, context: AppContext) -> None:
        self._ctx = context

    def explain(self, portfolio_id: str, period: Period = "inception") -> ValueChangeView:
        """Why the value changed over ``period``, the same dates and change
        as that row of :meth:`InsightsService.insights`."""
        with self._ctx.state() as state:
            book = self._book(state, portfolio_id)
            history = [(r.day, r.total_value) for r in load_pnl(state, portfolio_id=portfolio_id)]
            series = return_segments(state, portfolio_id)[-1]
            row = _row(period, series.points(history))
            if row is None or row.start_day is None:
                return _empty(book, period, series.kind, row)
            start = _shot(state, portfolio_id, row.start_day)
            end = _shot(state, portfolio_id, row.end_day)
            flows, flow_missing = flows_between(
                state, portfolio_id, start.day, end.day, fx_loader=lake_fx_loader(self._ctx.lake)
            )
            # never called a deposit, and never profit either (REQ-LEAD-CASH-5)
            unconfirmed = sum(
                m.amount
                for m in unconfirmed_inflows(
                    state, portfolio_id, fx_loader=lake_fx_loader(self._ctx.lake)
                )
                if start.day < m.day <= end.day
            )
            between = _between(state, book, start, end)
            ledger = None if book.at_broker else _split_ledger(state, portfolio_id)
        between.moves += [_Move("deposit", f.day, f.amount, None, None) for f in flows]
        result, missing, foreign = self._explain(book, start, end, between, ledger)
        missing = sorted({*missing, *flow_missing})
        return ValueChangeView(
            portfolio_id=portfolio_id,
            period=period,
            currency=book.base,
            series=series.kind,
            start_day=start.day,
            end_day=end.day,
            start_value=result.start.total,
            end_value=result.end.total,
            change=result.change,
            gain=None if flow_missing or unconfirmed else result.gain,
            unconfirmed=round(unconfirmed, 2) or None,
            parts=_parts(result.parts, book.base),
            costs=ValueCostsView(**vars(result.costs), currency=book.base),
            unexplained=ValueUnexplainedView(**vars(result.unexplained), currency=book.base),
            holdings=[
                HoldingChangeView(
                    symbol=h.symbol,
                    start_value=finite(h.start_value),
                    end_value=finite(h.end_value),
                    currency=book.base,
                    parts=_parts(h.parts, book.base),
                )
                for h in result.holdings
            ],
            account=_parts(result.account, book.base),
            unpriced=list(result.unpriced),
            fx_missing=missing,
            currency_not_counted=foreign,
            notes=_notes(book, result, missing, flow_missing, foreign, unconfirmed),
        )

    def _book(self, state: Any, portfolio_id: str) -> _Book:
        [row] = state.sql("SELECT kind, base_currency FROM portfolios WHERE id = ?", [portfolio_id])
        # the default portfolio can trade at the broker of [brokers].kind
        external = (
            portfolio_id == DEFAULT_PORTFOLIO_ID and self._ctx.settings.brokers.kind != "simulated"
        )
        return _Book(
            id=portfolio_id,
            base=str(row["base_currency"] or "USD").upper(),
            at_broker=row["kind"] == "broker" or external,
        )

    def _explain(
        self,
        book: _Book,
        start: _Shot,
        end: _Shot,
        between: _Between,
        ledger: _SplitLedger | None,
    ) -> tuple[ValueChange, list[str], bool]:
        """The split, the currencies with no rate, and whether a simulated
        book held shares in another currency."""
        symbols = {
            *start.positions, *end.positions, *start.broker, *end.broker,
            *(t.symbol for t in between.trades), *(m.symbol for m in between.moves if m.symbol),
        }  # fmt: skip
        money = {
            *(c for shot in (start, end) for _, _, c in shot.broker.values() if c),
            *(t.currency for t in between.trades if t.currency),
            *(t.fee_currency for t in between.trades if t.fee_currency),
            *(m.currency for m in between.moves if m.currency),
        }
        with self._ctx.lake() as lake:
            units = money_units(lake, symbols)
            closes = {
                d: {t: m.price for t, m in latest_marks(lake, symbols, d, units=units).items()}
                for d in {start.day, end.day}
            }
            counted = {(e.ticker, e.ex_date) for e in start.late if e.cause == "split"}
            splits = [
                s
                for s in _splits(lake, symbols, ledger, start.day)
                if (s.symbol, s.ex_date) not in counted
            ]
            needed = {*units.currencies.values(), *money} if book.at_broker else set()
            fx = (
                load_fx_rates(lake, {*needed, book.base}, end=end.day)
                if needed - {book.base}
                else FxRates([])
            )
        start, end = (shot.restated(closes[shot.day]) for shot in (start, end))
        rates = _Rates(book, units, fx)
        multiplier = InstrumentBook().multiplier

        def lines(shot: _Shot) -> dict[str, Line]:
            out: dict[str, Line] = {}
            for symbol in symbols:
                quantity = float(shot.positions.get(symbol, 0.0))
                close = closes[shot.day].get(symbol)
                price = close * multiplier(symbol) if close is not None else None
                currency = None
                if symbol in shot.broker:
                    quantity, value, currency = shot.broker[symbol]
                    if value is None:
                        currency = None  # Stonks' own close, in the currency of that close
                    elif quantity:
                        price = value / quantity
                rate = rates.of(symbol, currency, shot.day, needed=quantity != 0)
                out[symbol] = Line(quantity, price, rate)
            return out

        trades = [
            TradeEvent(
                symbol=t.symbol,
                day=t.day,
                quantity=t.quantity,
                price=t.price * multiplier(t.symbol),
                rate=rates.of(t.symbol, t.currency, t.day),
                fee=rates.fee(t),
                arrival=None if t.arrival is None else t.arrival * multiplier(t.symbol),
            )
            for t in between.trades
        ]
        cash = []
        for m in between.moves:
            rate = rates.of(m.symbol, m.currency, m.day)
            if rate is not None:
                cash.append(CashMove(m.kind, m.amount * rate, m.symbol))
        result = explain_change(
            _snapshot(start, lines(start)),
            _snapshot(end, lines(end)),
            trades=trades,
            splits=splits,
            cash=cash,
        )
        held = {s for shot in (start, end) for s, q in shot.positions.items() if q}
        foreign = not book.at_broker and any(
            units.currency(s, book.base) != book.base for s in held | {t.symbol for t in trades}
        )
        return result, sorted(rates.missing), foreign


class _Rates:
    """Units of the book's currency per unit of another one. A simulated
    book settles every amount one for one, as its ledger does."""

    def __init__(self, book: _Book, units: MoneyUnits, fx: FxRates) -> None:
        self._book, self._units, self._fx = book, units, fx
        self.missing: set[str] = set()

    def of(
        self, symbol: str | None, currency: str | None, day: date, *, needed: bool = True
    ) -> float | None:
        if not self._book.at_broker:
            return 1.0
        source = currency or (self._units.currency(symbol) if symbol else None) or self._book.base
        rate = self._fx.rate(source, self._book.base, day)
        if rate is None and needed:
            self.missing.add(source.upper())
        return rate

    def fee(self, trade: _Trade) -> float:
        """The fee in the book's currency: 0 without a rate, so an unknown
        fee stays visible as cash that is left over."""
        if not trade.fee:
            return 0.0
        rate = trade.fee_rate if self._book.at_broker else None
        if rate is None:
            rate = self.of(trade.symbol, trade.fee_currency or trade.currency, trade.day)
        return trade.fee * rate if rate is not None else 0.0


# ---- reads ---------------------------------------------------------------------------


def _row(period: Period, points: Sequence[tuple[date, float]]) -> PeriodPnl | None:
    rows = period_pnl(points, max_gap_days=DEFAULT_MAX_GAP_DAYS)
    return next((r for r in rows if r.period == period), None)


def _shot(state: Any, portfolio_id: str, day: date) -> _Shot:
    """The snapshot the P&L rows read for ``day``: its last one."""
    where, params = ledger_filter(state, "portfolio_snapshots", portfolio_id)
    row = state.sql(
        "SELECT id, taken_at, cash, positions_json, total_value, source FROM portfolio_snapshots"
        f" WHERE {where} AND COALESCE(as_of, substr(taken_at, 1, 10)) = ?"
        " ORDER BY id DESC LIMIT 1",
        [*params, day.isoformat()],
    )[0]
    broker: dict[str, tuple[float, float | None, str | None]] = {}
    if row["source"] == "sync":
        for r in state.sql(
            "SELECT raw_symbol, ticker, quantity, price, market_value, currency"
            " FROM broker_positions WHERE snapshot_id = ? ORDER BY raw_symbol",
            [row["id"]],
        ):
            symbol, quantity = str(r["ticker"] or r["raw_symbol"]), float(r["quantity"])
            value = r["market_value"]
            if value is None and r["price"] is not None:
                value = quantity * float(r["price"])
            if (seen := broker.get(symbol)) is not None:  # two listings of one ticker
                quantity += seen[0]
                value = None if value is None or seen[1] is None else value + seen[1]
            broker[symbol] = (quantity, None if value is None else float(value), r["currency"])
    return _Shot(
        day=day,
        taken_at=_moment(row["taken_at"]),
        cash=float(row["cash"]),
        total=float(row["total_value"]),
        positions={str(t): float(q) for t, q in json.loads(row["positions_json"] or "{}").items()},
        broker=broker,
        late=late_events(state, int(row["id"])),
    )


def _snapshot(shot: _Shot, lines: Mapping[str, Line]) -> Snapshot:
    return Snapshot(shot.day, shot.cash, shot.total, lines)


def _between(state: Any, book: _Book, start: _Shot, end: _Shot) -> _Between:
    def new(day: date, at: datetime | None = None) -> bool:
        return end.shows(day, at, at_broker=book.at_broker) and not start.shows(
            day, at, at_broker=book.at_broker
        )

    trades = [t for t in _trades(state, book.id) if new(t.day, t.at)]
    activities = _activities(state, book.id)
    moves = [m for m in activities if new(m.day)]
    if not book.at_broker:
        counted = {(e.ticker, e.ex_date) for e in start.late if e.cause == "dividend"}
        moves += [m for m in _ledger_dividends(state, book.id, counted) if new(m.day)]
    # A broker's own entries hold the real charge. Without any, the stored
    # estimate is the only record of it.
    if not (book.at_broker and activities):
        moves += [m for m in _financing(state, book.id) if new(m.day)]
    return _Between(trades, moves)


def _trades(state: Any, portfolio_id: str) -> list[_Trade]:
    out = [
        _Trade(
            symbol=str(r["ticker"]),
            day=_day(r["filled_at"]),
            at=_moment(r["filled_at"]),
            quantity=float(r["quantity"]) * (1 if r["side"] == "buy" else -1),
            price=float(r["price"]),
            currency=None,
            fee=float(r["fee"] or 0.0),
            fee_currency=r["fee_currency"],
            fee_rate=r["fee_fx_rate"],
            # moved with the fill through a split, like its price
            arrival=None if r["arrival"] is None else float(r["arrival"]),
        )
        for r in state.sql(
            f"SELECT f.ticker, {AS_TRADED}, f.arrival_price * f.split_factor AS arrival,"
            " f.fee, f.fee_currency, f.fee_fx_rate, f.filled_at, o.side"
            " FROM fills f JOIN orders o ON o.client_id = f.order_client_id"
            " WHERE COALESCE(f.portfolio_id, o.portfolio_id) = ? ORDER BY f.filled_at, f.id",
            [portfolio_id],
        )
    ]
    for t in outside_trades(state, portfolio_id):
        # a statement names the day alone
        timed = t.traded_at.timetz().replace(tzinfo=None) != time()
        out.append(
            _Trade(
                symbol=t.symbol,
                day=t.traded_at.date(),
                at=t.traded_at if timed else None,
                quantity=t.quantity if t.side == "buy" else -t.quantity,
                price=t.price,
                currency=t.currency,
                fee=t.fee,
            )
        )
    return out


def _activities(state: Any, portfolio_id: str) -> list[_Move]:
    """The cash entries a broker or an import brought, deposits and trades
    left to their own readers."""
    doubled = matched_import_ids(state, portfolio_id)
    out: list[_Move] = []
    for r in state.sql(
        "SELECT id, kind, trade_date, amount, currency, ticker, raw_symbol FROM broker_activities"
        " WHERE portfolio_id = ? AND kind IN ('dividend', 'interest', 'fee', 'other')"
        " AND amount IS NOT NULL AND trade_date IS NOT NULL ORDER BY trade_date, id",
        [portfolio_id],
    ):
        amount = float(r["amount"])
        if int(r["id"]) in doubled or not amount:
            continue
        kind: MoveKind = "cash"
        if r["kind"] == "dividend":
            kind = "dividend"
        elif r["kind"] == "fee" or (r["kind"] == "interest" and amount < 0):
            kind = "cost"
        symbol = r["ticker"] or r["raw_symbol"]
        out.append(_Move(kind, _day(r["trade_date"]), amount, r["currency"] or None, symbol))
    return out


def _ledger_dividends(
    state: Any, portfolio_id: str, counted: Collection[tuple[str, date]] = ()
) -> list[_Move]:
    """Dividends the ledger paid, on the day a run booked them. Those of
    ``counted`` (ticker, ex-date) are in the first snapshot already."""
    return [
        _Move("dividend", _day(r["day"]), float(r["cash_delta"]), None, str(r["ticker"]))
        for r in state.sql(
            "SELECT ticker, ex_date, COALESCE(booked_on, ex_date) AS day, cash_delta"
            " FROM corporate_action_ledger WHERE portfolio_id = ? AND kind = 'dividend'"
            " AND cash_delta <> 0 ORDER BY day, ticker",
            [portfolio_id],
        )
        if (str(r["ticker"]), _day(r["ex_date"])) not in counted
    ]


def _financing(state: Any, portfolio_id: str) -> list[_Move]:
    # Charges are stored as cash changes: negative when paid. Interest on a
    # debit balance names no instrument.
    return [
        _Move("cost", _day(r["as_of"]), float(r["amount"]), None, r["ticker"] or None)
        for r in state.sql(
            "SELECT as_of, ticker, amount FROM financing_charges WHERE portfolio_id = ?"
            " AND amount <> 0 ORDER BY as_of, id",
            [portfolio_id],
        )
    ]


@dataclass(frozen=True)
class _SplitLedger:
    """What a simulated book's ledger says about splits."""

    #: The splits that changed its shares.
    booked: tuple[SplitEvent, ...]
    #: Every split it has been through by symbol, ex-date to ratio, those
    #: that touched nothing included.
    seen: Mapping[str, Mapping[date, float]]
    #: Splits up to this day were booked on their ex-date, before the ledger.
    older_until: date | None


def _split_ledger(state: Any, portfolio_id: str) -> _SplitLedger:
    booked: list[SplitEvent] = []
    seen: defaultdict[str, dict[date, float]] = defaultdict(dict)
    for r in state.sql(
        "SELECT ticker, ex_date, booked_on, value, quantity_before, quantity_after"
        " FROM corporate_action_ledger WHERE portfolio_id = ? AND kind = 'split'"
        " AND value > 0 ORDER BY ex_date, ticker",
        [portfolio_id],
    ):
        symbol, ex_date = str(r["ticker"]), _day(r["ex_date"])
        seen[symbol][ex_date] = float(r["value"])
        if r["quantity_before"] != r["quantity_after"]:
            on = _day(r["booked_on"] or r["ex_date"])
            booked.append(SplitEvent(symbol, ex_date, on, float(r["value"])))
    start = state.sql(
        "SELECT start_as_of FROM corporate_action_ledger_start WHERE portfolio_id = ?",
        [portfolio_id],
    )
    return _SplitLedger(tuple(booked), dict(seen), _day(start[0]["start_as_of"]) if start else None)


def _splits(
    lake: Any, symbols: Iterable[str], ledger: _SplitLedger | None, since: date
) -> list[SplitEvent]:
    """The splits a book went through. A broker's holdings (no ledger) show
    one on its ex-date. A simulated book's ledger says when each was booked.
    One after ``since`` that the ledger has not seen yet is not in any
    snapshot, while the prices already are the ones after it. One the ledger
    holds under the date another vendor gave it counts once."""
    actions = LakeCorporateActions(lake).load(sorted(symbols))
    stored = {
        symbol: [
            SplitEvent(symbol, e.ex_date, e.ex_date, e.ratio)
            for e in events
            if isinstance(e, Split)
        ]
        for symbol, events in actions.by_ticker.items()
    }
    if ledger is None:
        return [s for splits in stored.values() for s in splits]
    out = list(ledger.booked)
    unseen = [
        s
        for symbol, splits in stored.items()
        for s in new_events(
            splits, ledger.seen.get(symbol, {}), day=lambda s: s.ex_date, value=lambda s: s.ratio
        )
    ]
    for s in unseen:
        if ledger.older_until is not None and s.ex_date <= ledger.older_until:
            out.append(s)
        elif s.ex_date > since:
            out.append(replace(s, booked_on=date.max))
    return out


def _moment(value: Any) -> datetime:
    at = datetime.fromisoformat(str(value))
    return at.replace(tzinfo=UTC) if at.tzinfo is None else at.astimezone(UTC)


def _day(value: Any) -> date:
    return date.fromisoformat(str(value)[:10])


# ---- the view ------------------------------------------------------------------------


def _parts(parts: Parts, base: str) -> ValuePartsView:
    amounts = dict(vars(parts))
    return ValuePartsView(
        exchange_rates=amounts.pop("currency"), **amounts, total=parts.total, currency=base
    )


def _empty(
    book: _Book, period: Period, series: SeriesKind, row: PeriodPnl | None
) -> ValueChangeView:
    return ValueChangeView(
        portfolio_id=book.id,
        period=period,
        currency=book.base,
        series=series,
        start_day=None,
        end_day=row.end_day if row else None,
        start_value=None,
        end_value=row.end_value if row else None,
        change=None,
        gain=None,
        parts=None,
        costs=None,
        unexplained=None,
        account=None,
        notes=["Not enough history for this period yet."],
    )


def _notes(
    book: _Book,
    result: ValueChange,
    missing: Sequence[str],
    flow_missing: Sequence[str],
    foreign: bool,
    unconfirmed: float = 0.0,
) -> list[str]:
    notes: list[str] = []
    if result.unpriced:
        notes.append(
            f"{', '.join(result.unpriced)}: no price or exchange rate, so the effect is in what "
            "is left over."
        )
    if missing:
        notes.append(
            f"No exchange rate from {', '.join(missing)} to {book.base}. Amounts in it are in "
            "what is left over until a rate is loaded."
        )
    if flow_missing:
        notes.append(
            f"A deposit or withdrawal in {', '.join(flow_missing)} could not be converted, so it "
            "is in what is left over and there is no gain to quote."
        )
    if unconfirmed:
        notes.append(
            f"Cash went up by {unconfirmed:,.2f} {book.base}, not confirmed as a deposit, so it "
            "is in what is left over and there is no gain to quote."
        )
    if foreign:
        notes.append(
            "This paper portfolio counts shares in another currency one for one, so currency "
            "moves are not in its value."
        )
    return notes
